#!/usr/bin/env bash
# tools/install_tinyasr.sh - TinyASR (Telegram, Apache-2.0) for Ray's dictation in English, Croatian and German.
#
# Downloads the pinned source, language packs and detector, checks them, builds the library (cargo, no other crates) and puts
# everything in ~/.local/share/tinyasr (STRATA_TINYASR_DIR changes the folder).  serve/tinyasr.py uses it from there;
# without it, dictation stays on Whisper.  To remove it, delete the folder.
set -euo pipefail

DEST="${STRATA_TINYASR_DIR:-$HOME/.local/share/tinyasr}"
COMMIT=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
RAW="https://raw.githubusercontent.com/dkaraush/tinyasr/$COMMIT"
HF="https://huggingface.co/TelegramMessenger/TinyASR/resolve/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/models"
SOURCES=(Cargo.toml src/{compat,context,fbank,ffi,file,kernels,lib,model,no_std_runtime,onnx,par,pool,session,text,tinypar,vad,zapformer}.rs src/lid/{ffi,gemm,mod}.rs)
SOURCES_SHA=0d054268004d5556b312d39c190bff44adc8bf2308ed282d1871d40aa7edb670

for tool in curl cargo gunzip sha256sum; do
    command -v "$tool" >/dev/null || { echo "$tool is not installed" >&2; exit 1; }
done
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cd "$WORK"
mkdir -p src/lid models

echo "Downloading TinyASR (about 108 MB)..."
for f in "${SOURCES[@]}"; do curl -fsS --retry 2 -o "$f" "$RAW/$f"; done
curl -fsS --retry 2 -o models/silero_vad.onnx.gz "$RAW/models/silero_vad.onnx.gz"
curl -fsSL --retry 2 -o models/en-ru-uk.tzf.gz "$HF/en-ru-uk.tzf.gz"
curl -fsSL --retry 2 -o models/bg-sr-hr-bs-sl-mk.tzf.gz "$HF/bg-sr-hr-bs-sl-mk.tzf.gz"
curl -fsSL --retry 2 -o models/fr-de.tzf.gz "$HF/fr-de.tzf.gz"
curl -fsSL --retry 2 -o models/tinylid.bin.gz "$HF/tinylid.bin.gz"
cat "${SOURCES[@]}" | sha256sum | grep -q "^$SOURCES_SHA " || { echo "the source is not the checked one" >&2; exit 1; }
sha256sum -c --quiet <<'SUMS'
4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13  models/silero_vad.onnx.gz
5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53  models/en-ru-uk.tzf.gz
5a0818f88129b4ca15a6e5684901329a056661d9b8b8025d69ac8bb242d9d189  models/bg-sr-hr-bs-sl-mk.tzf.gz
bad824503ae2250abab9004e36e863746e540209e01200a2294314e185a6b226  models/fr-de.tzf.gz
40237963d6012b31ac8a62a3efe887f0a1a1a07ed6dd99bf0b3e48b739029876  models/tinylid.bin.gz
SUMS

echo "Building..."
CARGO_TARGET_DIR="$WORK/target" cargo rustc --quiet --offline --release --features c-api --lib --crate-type cdylib
gunzip models/*.gz
mkdir -p "$DEST"
# a copy next to the old file, then a rename: a dictation that runs meanwhile keeps the file it opened
for f in target/release/libtinyasr.so models/*; do
    install -m 644 "$f" "$DEST/.new"
    mv "$DEST/.new" "$DEST/$(basename "$f")"
done
# word lists for telling the languages apart by their words, from the system's Hunspell dictionaries where installed
mkdir -p "$DEST/words"
for l in en_US hr_HR de_DE; do
    if [ -f "/usr/share/hunspell/$l.dic" ] && [ -f "/usr/share/hunspell/$l.aff" ]; then
        cp -L "/usr/share/hunspell/$l".{dic,aff} "$DEST/words/"
    elif [ ! -f "$DEST/words/$l.dic" ]; then
        echo "No Hunspell dictionary $l: Automatic judges that language by its sound only."
    fi
done
echo "TinyASR is in $DEST"
