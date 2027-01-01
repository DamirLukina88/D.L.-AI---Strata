#!/usr/bin/env bash
#
# Installs everything the demo needs on Linux: dictation, and a voice. For Windows, there is install.bat.
#
#     ./install.sh                with Ray's own voice, for NON-COMMERCIAL USE ONLY
#     ./install.sh --free-voice   with the voice "john", free for every use
#     ./install.sh --no-voice     only the dictation
#
# It can be started again at any time. Without an option, a free voice that was chosen earlier stays.
#
# Everything goes into the folder "downloads" beside this file, and nothing else on the computer is changed. To remove
# it, delete that folder. If something fails, start the script again: finished downloads are kept.
set -euo pipefail
cd "$(dirname "$0")"

# We always install these exact versions, the ones we have tested. A changed file is refused (see "check" below).
TINYASR_COMMIT=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
MODELS_COMMIT=0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239
SOURCE_URL="https://raw.githubusercontent.com/dkaraush/tinyasr/$TINYASR_COMMIT"
MODELS_URL="https://huggingface.co/TelegramMessenger/TinyASR/resolve/$MODELS_COMMIT/models"

PIPER_URL="https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_linux_x86_64.tar.gz"
PIPER_SUM=a50cb45f355b7af1f6d758c1b360717877ba0a398cc8cbe6d2a7a3a26e225992
# Newer versions of these voices need a newer Piper, so this one is fixed as well.
VOICES_URL="https://huggingface.co/rhasspy/piper-voices/resolve/a6a610ca99eea18a5730d7db5b46ad129b80d5ac/en/en_US"

SOURCE_FILES=(
    Cargo.toml
    src/{compat,context,fbank,ffi,file,kernels,lib,model,no_std_runtime,onnx,par,pool,session,text,tinypar,vad,zapformer}.rs
    src/lid/{ffi,gemm,mod}.rs
)
SOURCE_SUM=0d054268004d5556b312d39c190bff44adc8bf2308ed282d1871d40aa7edb670

if [ $# -gt 1 ]; then
    echo "Please use only one option: ./install.sh [--free-voice | --no-voice]" >&2
    exit 1
fi
has_voice() { [ -f "downloads/voices/en_US-$1-medium.onnx.json" ]; }

case "${1:-}" in
    "") if has_voice john && ! has_voice hfc_male; then voice=john; else voice=hfc_male; fi ;;
    --free-voice) voice=john ;;
    --no-voice) voice="" ;;
    *) echo "Use: ./install.sh [--free-voice | --no-voice]" >&2; exit 1 ;;
esac

# First we look for everything that is missing, so that nobody has to start again and again.
missing=()
[ "$(uname -s)" = Linux ] || missing+=("Linux: on Windows, use install.bat. There is no installer for other systems yet")
node -e 'const [a, b] = process.versions.node.split("."); process.exit(a > 24 || (a == 24 && b >= 12) ? 0 : 1)' 2>/dev/null \
    || missing+=("Node 24.12 or newer: https://nodejs.org")
# TinyASR uses parts of Rust that came with version 1.89, in August 2025. Many Linux distributions bring an older one.
rust=$(cargo --version 2>/dev/null | cut -d' ' -f2) || true
printf '1.89.0\n%s\n' "$rust" | sort --check=quiet --version-sort || missing+=("Rust 1.89 or newer: https://rustup.rs")
command -v cc >/dev/null || missing+=("a C compiler, which Rust needs: the package \"gcc\" of your system")
for program in curl tar gunzip iconv sha256sum; do
    command -v "$program" >/dev/null || missing+=("$program: the package of your system")
done
if [ ${#missing[@]} -gt 0 ]; then
    echo "Please install this first, and then start ./install.sh again:" >&2
    printf '  - %s\n' "${missing[@]}" >&2
    exit 1
fi
mkdir -p downloads/tinyasr/src/lid downloads/models/words downloads/bin downloads/voices

# Downloads one file, unless it is there already.
fetch() {
    local address=$1 file=$2
    [ -f "$file" ] && return
    curl --fail --silent --show-error --location --retry 2 --output "$file.part" "$address"
    mv "$file.part" "$file" # only a complete file gets its real name
}

# Stops when a downloaded file is not exactly the one we have tested.
check() {
    local sum=$1 file=$2
    if ! echo "$sum  $file" | sha256sum --check --quiet; then
        rm "$file"
        echo "This download is damaged or was changed: $file" >&2
        exit 1
    fi
}

echo "1/5  TinyASR, the speech recognition (source code)"
for file in "${SOURCE_FILES[@]}"; do
    fetch "$SOURCE_URL/$file" "downloads/tinyasr/$file"
done
if ! (cd downloads/tinyasr && cat "${SOURCE_FILES[@]}") | sha256sum | grep -q "^$SOURCE_SUM "; then
    echo "TinyASR's source is not the version we tested. Delete downloads/tinyasr and try again." >&2
    exit 1
fi

echo "2/5  Models for English, Croatian and German (108 MB)"
# The check sum of each file, and where it comes from.
while read -r sum address; do
    packed="downloads/models/$(basename "$address")"
    model="${packed%.gz}"
    [ -f "$model" ] && continue
    fetch "$address" "$packed"
    check "$sum" "$packed"
    gunzip --stdout "$packed" > "$model.part"
    mv "$model.part" "$model" # only a complete file gets its real name
    rm "$packed"
done <<LIST
4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13 $SOURCE_URL/models/silero_vad.onnx.gz
40237963d6012b31ac8a62a3efe887f0a1a1a07ed6dd99bf0b3e48b739029876 $MODELS_URL/tinylid.bin.gz
5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53 $MODELS_URL/en-ru-uk.tzf.gz
5a0818f88129b4ca15a6e5684901329a056661d9b8b8025d69ac8bb242d9d189 $MODELS_URL/bg-sr-hr-bs-sl-mk.tzf.gz
bad824503ae2250abab9004e36e863746e540209e01200a2294314e185a6b226 $MODELS_URL/fr-de.tzf.gz
LIST

# Copies a word list as UTF-8, the only kind of text the recognizer reads. Some distributions still bring older ones. The
# file with the rules (.aff) names the kind of text. If it does not, the text is ISO8859-1.
copy_words() {
    local from=$1 to=$2 kind ending
    kind=$(LC_ALL=C tr -d '\r\357\273\277' < "$from.aff" | LC_ALL=C sed -n 's/^SET  *//p' | head -n 1)
    for ending in aff dic; do
        iconv -c --from-code="${kind:-ISO8859-1}" --to-code=UTF-8 "$from.$ending" \
            | LC_ALL=C sed $'1s/^\xef\xbb\xbf//; s/^SET .*/SET UTF-8/' > "$to.$ending"
    done
}

echo "3/5  Word lists"
# They help to notice when the wrong language was heard. We use the ones of the system, and do not download any.
for language in en_US hr_HR de_DE; do
    found=""
    for folder in /usr/share/hunspell /usr/share/myspell /usr/share/myspell/dicts; do
        if [ -f "$folder/$language.dic" ] && [ -f "$folder/$language.aff" ]; then
            copy_words "$folder/$language" "downloads/models/words/$language"
            found=yes
            break
        fi
    done
    [ -n "$found" ] || echo "     No Hunspell list for $language. It works without, but may mix up languages more often (see README.md)."
done

echo "4/5  Building the recognizer"
# The compiler has a remark about TinyASR's code that helps nobody here, so its remarks are switched off. Errors still show.
RUSTFLAGS="--cap-lints allow" cargo build --release --locked --quiet --manifest-path recognizer/Cargo.toml --target-dir downloads/build
install downloads/build/release/voice-recognizer downloads/bin/voice-recognizer
rm -r downloads/build # only needed while building
downloads/bin/voice-recognizer downloads/models list > /dev/null \
    || echo "     It was built, but it does not start. Everything else works without it. The line above says why." >&2

if [ -z "$voice" ]; then
    echo "5/5  No voice, as you wished"
elif [ "$(uname -m)" != x86_64 ]; then
    echo "5/5  No voice: we have only tested Piper on x86_64 processors. README.md shows how to use your own Piper."
else
    echo "5/5  Piper and the voice \"$voice\" (90 MB)"
    if [ "$voice" = hfc_male ]; then
        echo "     Ray's voice is for NON-COMMERCIAL USE ONLY (CC BY-NC-SA 4.0)."
        echo "     For any other use: ./install.sh --free-voice"
    fi
    if [ ! -x downloads/piper/piper ]; then
        fetch "$PIPER_URL" downloads/piper.tar.gz
        check "$PIPER_SUM" downloads/piper.tar.gz
        # Unpacked in another place first, so that a folder with the name "piper" is always complete.
        rm -rf downloads/unpacking downloads/piper
        mkdir downloads/unpacking
        tar --extract --gzip --file downloads/piper.tar.gz --directory downloads/unpacking
        mv downloads/unpacking/piper downloads/piper
        rm -r downloads/unpacking downloads/piper.tar.gz
    fi
    while read -r name sum file; do
        [ "$name" = "$voice" ] || continue
        fetch "$VOICES_URL/$name/medium/$file" "downloads/voices/$file"
        check "$sum" "downloads/voices/$file"
    done <<LIST
hfc_male d11e403a02bdf5a670c877b3dc56e0e1c8cece6fb30289586314dffdc0a78cb0 en_US-hfc_male-medium.onnx
hfc_male f66847424aed0bf99ecbb5d7cfde47c0a906f426a0daf7c46f305e7d21afd886 en_US-hfc_male-medium.onnx.json
john 789c6c875726e627ddee93d51d8727859abe9c091c3d141591f4b83c2072e988 en_US-john-medium.onnx
john af60f177b6b550f3d7a302720c0fb89e7f94a82b5dca464775ef63b1c69ba09a en_US-john-medium.onnx.json
LIST
    if [ "$voice" = john ] && has_voice hfc_male; then
        rm downloads/voices/en_US-hfc_male-medium.onnx{,.json}
        echo "     Ray's own voice was removed, so that only the free one is left."
    fi
fi

echo "Done. Start with: npm start"
