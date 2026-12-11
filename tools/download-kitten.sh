#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Puts Kitten TTS 2 Mini (KittenML, Apache-2.0) into cache/kitten: the int8
# ONNX model, the vocabulary and the Italian and English voice packs (about
# 96 MB). build.sh copies them into the image; the four Italian voices are
# described in usr/share/zeta/voices/*-kitten.onnx.json.
#
# The files come from one pinned revision of the model repository and each
# must match the SHA-256 checksum written below. A copy already verified on
# this computer (.cache/v50/models-dl/kitten-tts-2-mini, or KITTEN_LOCAL) is
# used first, as a hard link when possible: nothing is downloaded twice.
#
#   tools/download-kitten.sh        (build.sh calls it if anything is missing)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
C="$ROOT/cache/kitten"
LOCAL="${KITTEN_LOCAL:-$ROOT/.cache/v50/models-dl/kitten-tts-2-mini}"
REVISION=8e89ae2a718ee4bb893c67d67657e520e6112faf
URL="https://huggingface.co/KittenML/kitten-tts-2-mini/resolve/$REVISION"
mkdir -p "$C"

sha() { shasum -a 256 "$1" | cut -d' ' -f1; }

fetch() {   # FILE SHA256
    local f="$C/$1"
    if [ -s "$f" ] && [ "$(sha "$f")" = "$2" ]; then return 0; fi
    rm -f "$f"
    if [ -s "$LOCAL/$1" ] && [ "$(sha "$LOCAL/$1")" = "$2" ]; then
        ln "$LOCAL/$1" "$f" 2>/dev/null || cp -X "$LOCAL/$1" "$f"
        return 0
    fi
    echo "downloading $1…"
    curl -fL --retry 5 --retry-delay 3 -o "$f.partial" "$URL/$1"
    if [ "$(sha "$f.partial")" != "$2" ]; then
        rm -f "$f.partial"; echo "wrong checksum: $1" >&2; exit 1
    fi
    mv "$f.partial" "$f"
}

fetch kitten_tts_2_mini.onnx fa821c1cdd8f7fbfdbd5d1cae0a767673871d62696b85af7db059a9bd26b42d2
fetch vocab.json             b007200ac2a7973ac25c509f8346815076b9d9f33758cb0bfe4de99e2f58f851
fetch voices_it.npz          1c9d98962dd50e240450d5316a1ad80f32d67f9b2919c9419422359d1c4333d6
fetch voices_en.npz          5c18573d075f53f6f218c2056dfc84ad10e976e81e23d55e5a7a6adc6e9135a4
echo "Kitten TTS 2 Mini ready in $C (revision ${REVISION:0:12}, checksums verified)"
