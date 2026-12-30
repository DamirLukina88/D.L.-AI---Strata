//! "Is this a real word?"
//!
//! Speech written down in the wrong language is mostly nonsense, and a dictionary notices that at once. The word lists
//! are the ones that Firefox and LibreOffice use for spell checking (Hunspell format): a `.dic` file with the words and
//! an `.aff` file with the rules for their endings.

use std::path::Path;

use spellbook::Dictionary;

/// The spell checking dictionary of one language.
pub struct WordList(Dictionary);

impl WordList {
    /// Loads `<name>.dic` and `<name>.aff`, for example "de_DE". Nothing when they are missing or cannot be used: then
    /// that language is simply judged by its sound alone.
    pub fn load(folder: &Path, name: &str) -> Option<WordList> {
        let read = |ending: &str| std::fs::read_to_string(folder.join(format!("{name}.{ending}"))).ok();
        Dictionary::new(&read("aff")?, &read("dic")?).ok().map(WordList)
    }

    /// How much of a text is real words, from 0 (nothing, or no text) to 1 (everything).
    ///
    /// Letters are counted instead of words, because long words say much more than short ones: "in" or "to" exist in
    /// many languages. The `ignored` words do not count at all: names are not in a dictionary.
    pub fn real_share(&self, text: &str, ignored: &[&str]) -> f32 {
        let (mut real, mut all) = (0, 0);
        for word in split_into_words(text).filter(|word| !ignored.contains(word)) {
            let letters = word.chars().count();
            all += letters;
            if self.knows(word) {
                real += letters;
            }
        }
        real as f32 / all.max(1) as f32
    }

    /// Whether the word is in the list, as written, in small letters, or with a capital first letter. The first word of
    /// a sentence has a capital that the list may lack, and German nouns have one that the recognizer may lack.
    fn knows(&self, word: &str) -> bool {
        let small = word.to_lowercase();
        self.0.check(word) || self.0.check(&small) || self.0.check(&with_capital(&small))
    }
}

/// The word with its first letter as a capital.
fn with_capital(word: &str) -> String {
    let mut letters = word.chars();
    letters.next().map_or_else(String::new, |first| first.to_uppercase().chain(letters).collect())
}

/// The words of a text, without numbers and punctuation. An apostrophe inside a word belongs to it: "don't".
fn split_into_words(text: &str) -> impl Iterator<Item = &str> {
    text.split(|c: char| !(c.is_alphabetic() || c == '\'' || c == '’'))
        .map(|word| word.trim_matches(['\'', '’']))
        .filter(|word| !word.is_empty())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A tiny dictionary: "see" and "House", nothing else.
    fn tiny() -> WordList {
        WordList(Dictionary::new("SET UTF-8\n", "2\nsee\nHouse\n").unwrap())
    }

    #[test]
    fn finds_words_with_apostrophes_and_without_numbers() {
        let words: Vec<&str> = split_into_words("Don't pay 25 'euros', Čedo!").collect();
        assert_eq!(words, ["Don't", "pay", "euros", "Čedo"]);
    }

    #[test]
    fn counts_letters_and_ignores_names() {
        // 8 of 12 letters are real words: See (3) and house (5), but not blah (4)
        assert_eq!(tiny().real_share("See house blah", &[]), 8.0 / 12.0);
        assert_eq!(tiny().real_share("See house ROCm", &["ROCm"]), 1.0);
        assert_eq!(tiny().real_share("", &[]), 0.0);
    }
}
