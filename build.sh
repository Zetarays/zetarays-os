#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds the ZETA RAYS ISO inside a Debian 13 container.
# Usage:  ./build.sh            -> amd64 ISO (Intel/AMD PCs)
#         ./build.sh arm64      -> arm64 ISO (to test it quickly on the Mac in a VM)
#         LITE=1 ./build.sh ARCH -> the lite ISO: no chat model inside, ZETA
#                                  downloads it at the first start (docs/BUILD.md)
# Requires Docker (on the Mac: Colima with Rosetta).
set -euo pipefail

ARCH="${1:-amd64}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
OUT="$ROOT/out"
mkdir -p "$OUT"

# Release version: the VERSION file at the top of the repository is the only
# place where it is written (see docs/BUILD.md, "Version").
ZETA_VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION" 2>/dev/null || true)"
if ! [[ "$ZETA_VERSION" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]]; then
  echo "ERROR: VERSION is missing or not a version number (e.g. 2.1): '$ZETA_VERSION'" >&2
  exit 1
fi
# The lite image (6.0): everything but the chat models, about 4.7 GB less
LITE="${LITE:-0}"
case "$LITE" in
  0) IMAGE="$ARCH"; EDITION=full ;;
  1) IMAGE="$ARCH-lite"; EDITION=lite ;;
  *) echo "ERROR: LITE must be 0 or 1, not '$LITE'" >&2; exit 1 ;;
esac
ISO_NAME="zetarays-$ZETA_VERSION-$IMAGE.iso"
LOG="$OUT/build-$IMAGE.log"

python3 "$ROOT/tools/gen-assets.py"
# ZETA translations: every string shown by ZETA must have its translation,
# then po/*.po become the .mo files the system reads (never stale ones)
python3 "$ROOT/tools/i18n.py" check >/dev/null || { python3 "$ROOT/tools/i18n.py" check | tail -20; echo "ZETA RAYS: translations incomplete" >&2; exit 1; }
rm -f "$ROOT"/live-build/config/includes.chroot/usr/share/locale/*/LC_MESSAGES/zetarays.mo
python3 "$ROOT/tools/i18n.py" compile


# --- Local AI models (tools/download-ai-model.sh): not stored in the repository ---
CHAT_MODELS=$(sed -n 's/^MODELS="\(.*\)"$/\1/p' "$ROOT/tools/download-ai-model.sh")
LITE_DROP=""
if [ "$LITE" = 1 ]; then
  # the files only the chat models use stay out of the image (the container
  # deletes them from its copy of the sources); their pinned manifests stay in
  # /usr/share/zeta/ai-models for the download at the first start
  # shellcheck disable=SC2086
  LITE_DROP=$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$ROOT/live-build/config/includes.chroot/usr/lib/zeta" \
              python3 -m intelligence.model_store exclusive $CHAT_MODELS | tr '\n' ' ') \
    || { echo "ERROR: the pinned AI models can't be read" >&2; exit 1; }
else
  "$ROOT/tools/download-ai-model.sh" || { echo "ERROR: AI model not available" >&2; exit 1; }
fi
# Search by meaning (5.0): its model goes into the image unless ZETA_SEMANTIC_MODEL=no (from models-dl, checked)
"$ROOT/tools/download-embedding-model.sh" || { echo "ERROR: embedding model not available" >&2; exit 1; }

# --- Ollama runtime: from the local cache, not from the network ---
# The AI engine used to be downloaded from GitHub on every build. When the
# download failed (slow network, GitHub unreachable) the hook carried on
# silently and the image came out with the model but without the engine: ZETA
# did not work, and the build still reported success. Now the runtime is
# downloaded ONCE into cache/ and goes into the image from there; the network
# is only needed the first time.
# The version is fixed and the file is checked against the checksum Ollama
# publishes for it (tools/data/ollama.json): a new version is a deliberate
# change, never whatever "latest" is on the day of the build.
OLLAMA_VERSION=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$ROOT/tools/data/ollama.json")
OLLAMA_SHA256=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["sha256"][sys.argv[2]])' "$ROOT/tools/data/ollama.json" "$ARCH")
OLLAMA_CACHE="$ROOT/cache/ollama-linux-$ARCH.tar.zst"
OLLAMA_DEST="$ROOT/live-build/config/includes.chroot/usr/share/zeta/ollama-runtime.tar.zst"
ollama_ok() { [ -s "$1" ] && [ "$( (sha256sum "$1" 2>/dev/null || shasum -a 256 "$1") | cut -d' ' -f1)" = "$OLLAMA_SHA256" ]; }
if ! ollama_ok "$OLLAMA_CACHE"; then
  echo "Ollama $OLLAMA_VERSION runtime not cached for $ARCH: downloading it once…"
  mkdir -p "$ROOT/cache"
  curl -fL --retry 5 --retry-delay 3 --retry-all-errors --max-time 1800 \
       -o "$OLLAMA_CACHE.tmp" \
       "https://github.com/ollama/ollama/releases/download/v$OLLAMA_VERSION/ollama-linux-$ARCH.tar.zst" \
    && ollama_ok "$OLLAMA_CACHE.tmp" && mv "$OLLAMA_CACHE.tmp" "$OLLAMA_CACHE" \
    || { rm -f "$OLLAMA_CACHE.tmp"; echo "ERROR: could not obtain the Ollama $OLLAMA_VERSION runtime for $ARCH (download or checksum)." >&2; exit 1; }
fi
mkdir -p "$(dirname "$OLLAMA_DEST")"
cp -f "$OLLAMA_CACHE" "$OLLAMA_DEST"

# --- Voice: Kokoro and Piper (natural synthesis), Vosk (recognition), from the cache ---
# Same as Ollama: downloaded once into cache/ and from there into the image.
# On October 7 a transient DNS error during the download had left amd64
# without a voice: the build must not depend on the network.
case "$ARCH" in arm64) VOICE_ARCH=aarch64 ;; *) VOICE_ARCH=x86_64 ;; esac
PIPER_DEST="$ROOT/live-build/config/includes.chroot/usr/share/zeta/piper-cache"
VOSK_DEST="$ROOT/live-build/config/includes.chroot/usr/share/zeta/vosk-cache"
# Kitten TTS 2 Mini (5.0, four more Italian voices): pinned, checked, no second download
"$ROOT/tools/download-kitten.sh" || { echo "ERROR: Kitten voices not available: run tools/download-kitten.sh" >&2; exit 1; }
for f in "$ROOT/cache/piper/piper_linux_$VOICE_ARCH.tar.gz" "$ROOT/cache/vosk/$VOICE_ARCH" "$ROOT/cache/vosk/models" \
         "$ROOT/cache/piper/voices/it_IT-serena-high.onnx" \
         "$ROOT/cache/kokoro/kokoro-v1.0.int8.onnx" "$ROOT/cache/kokoro/voices-v1.0.bin"; do
  [ -e "$f" ] || { echo "ERROR: $f is missing (ZETA's voice): run tools/download-voice.sh" >&2; exit 1; }
done
ls "$ROOT"/cache/piper/voices/*.onnx >/dev/null 2>&1 || { echo "ERROR: the Piper voices are missing from cache/piper/voices" >&2; exit 1; }
rm -rf "$PIPER_DEST" "$VOSK_DEST"
mkdir -p "$PIPER_DEST/voices" "$PIPER_DEST/kokoro" "$PIPER_DEST/kitten" "$VOSK_DEST"
# -X: without the Mac's extended attributes (they would end up in the image)
cp -X "$ROOT/cache/piper/piper_linux_$VOICE_ARCH.tar.gz" "$PIPER_DEST/"
cp -X "$ROOT"/cache/piper/voices/*.onnx "$ROOT"/cache/piper/voices/*.onnx.json "$PIPER_DEST/voices/"
cp -X "$ROOT"/cache/kokoro/kokoro-v1.0.int8.onnx "$ROOT"/cache/kokoro/voices-v1.0.bin "$PIPER_DEST/kokoro/"
cp -X "$ROOT"/cache/kitten/kitten_tts_2_mini.onnx "$ROOT"/cache/kitten/vocab.json "$ROOT"/cache/kitten/voices_*.npz "$PIPER_DEST/kitten/"
cp -RX "$ROOT/cache/vosk/$VOICE_ARCH" "$ROOT/cache/vosk/models" "$VOSK_DEST/"

# --- Hyprland with the fix for the popup menu crash ---
# Built by tools/build-hyprland-zeta.sh (official Debian source + fix
# #15416). It stays in the image only for the duration of the build:
# hook 0350 installs it and hook 0400 deletes it.
HYPR_CACHE="$ROOT/cache/hyprland-zeta/$ARCH"
# libhyprutils-dev 0.13.1 (headers for hyprbars): from snapshot.debian.org
# when missing, checked against the SHA-1 checksum published by the archive
HU="$HYPR_CACHE/libhyprutils-dev_0.13.1-2~bpo13+1_$ARCH.deb"
case "$ARCH" in
  arm64) HU_SHA1=3694da8333b627317c59c8de87578a4490da456b ;;
  amd64) HU_SHA1=e87186879ee5ee33134ffeb38a9ad42d30e82c82 ;;
esac
if [ ! -s "$HU" ]; then
  mkdir -p "$HYPR_CACHE"
  curl -fsL --retry 3 -o "$HU.tmp" "https://snapshot.debian.org/file/$HU_SHA1" && mv "$HU.tmp" "$HU" \
    || { rm -f "$HU.tmp"; echo "ERROR: libhyprutils-dev could not be downloaded" >&2; exit 1; }
fi
echo "$HU_SHA1  $HU" | shasum -a 1 -c - >/dev/null || { echo "ERROR: wrong checksum for $HU" >&2; exit 1; }
HYPR_DEST="$ROOT/live-build/config/includes.chroot/usr/share/zeta/hyprland-patched"
rm -rf "$HYPR_DEST"; mkdir -p "$HYPR_DEST"
# libhyprutils-dev 0.13.1: the headers of the same hyprutils this Hyprland
# runs with (libhyprutils12). On October 3, 2026 the backports moved to 0.14,
# which does not build with Hyprland 0.55.2: hyprbars (the title bars) was
# skipped. Taken from snapshot.debian.org (SHA-1 checksum verified).
for p in hyprland hyprland-dev libaquamarine10 libaquamarine-dev libhyprutils-dev; do
  f=$(ls "$HYPR_CACHE"/${p}_*_"$ARCH".deb 2>/dev/null | head -1)
  [ -n "$f" ] || { echo "ERROR: $p is missing for $ARCH: run tools/build-hyprland-zeta.sh $ARCH" >&2; exit 1; }
  cp -f "$f" "$HYPR_DEST/"
done

# --- Colibri: the optional engine of ZETA CORE (Apache-2.0) --------------------
# Built by tools/build-colibri.sh from a pinned release; hook 0310 installs it
# in /usr/lib/zeta-colibri and deletes this file. Optional: without it the
# image is built anyway (Settings › AI then says Colibri isn't installed).
COLI_CACHE="$ROOT/cache/colibri/colibri-2.3.0-$ARCH.tar.zst"
COLI_DEST="$ROOT/live-build/config/includes.chroot/usr/share/zeta/colibri-runtime.tar.zst"
rm -f "$COLI_DEST"
if [ ! -s "$COLI_CACHE" ]; then
  "$ROOT/tools/build-colibri.sh" "$ARCH" || echo "WARNING: Colibri could not be built for $ARCH: the image ships without it" >&2
fi
[ -s "$COLI_CACHE" ] && cp -f "$COLI_CACHE" "$COLI_DEST"

# --- ZETA Share: LocalSend, official package from localsend.org -------------
# It is not in Debian: we use the .deb published by the authors, downloaded
# once into cache/ and checked against the SHA-256 checksum published on
# GitHub before every build. Hook 0360 installs it (with apt, which pulls in
# the dependencies).
LOCALSEND_VER=1.19.1
case "$ARCH" in
  arm64) LS_NAME=arm-64; LS_SHA=de0d03fa5d00d2769009cb9f5457e25bb5268b4ba721cb55327ba965184d6095 ;;
  amd64) LS_NAME=x86-64; LS_SHA=18b5973b332144b75470f1a28d51321da33ba698e286211226fe5278a0181ef8 ;;
esac
LS_FILE="LocalSend-$LOCALSEND_VER-linux-$LS_NAME.deb"
LS_CACHE="$ROOT/cache/localsend/$LS_FILE"
LS_DEST="$ROOT/live-build/config/includes.chroot/usr/share/zeta/localsend"
if [ ! -s "$LS_CACHE" ]; then
  mkdir -p "$(dirname "$LS_CACHE")"
  curl -fL --retry 5 --retry-delay 3 -o "$LS_CACHE.tmp" \
       "https://github.com/localsend/localsend/releases/download/v$LOCALSEND_VER/$LS_FILE" \
    && mv "$LS_CACHE.tmp" "$LS_CACHE" \
    || { rm -f "$LS_CACHE.tmp"; echo "ERROR: could not download LocalSend for $ARCH." >&2; exit 1; }
fi
echo "$LS_SHA  $LS_CACHE" | shasum -a 256 -c - >/dev/null 2>&1 \
  || { echo "ERROR: $LS_FILE does not match the official checksum: not using it." >&2; exit 1; }
rm -rf "$LS_DEST"; mkdir -p "$LS_DEST"
cp -f "$LS_CACHE" "$LS_DEST/"

# --- Package source of the ZETA RAYS updates (zeta-rays-release) -------------
# Built from tools/apt (sources file + public key); hook 9993 installs it.
# Without the key (tools/apt/gen-repo-key.py never run) the image has no
# ZETA RAYS updates source, and the log says so (docs/UPDATES.md).
REL_DEST="$ROOT/live-build/config/includes.chroot/usr/share/zeta/apt-release"
rm -rf "$REL_DEST"
if [ -s "$ROOT/tools/apt/zeta-rays-archive-keyring.gpg" ]; then
  python3 "$ROOT/tools/make-zeta-debs.py" --release-only --version "$ZETA_VERSION" --out "$REL_DEST" >/dev/null \
    || { echo "ERROR: the zeta-rays-release package could not be built" >&2; exit 1; }
else
  echo "WARNING: no repository key (tools/apt/gen-repo-key.py): image without ZETA RAYS updates" >&2
fi
# Cleanup on exit, in ONE single function. A «trap ... EXIT» replaces the
# previous one instead of adding to it: with two separate traps, on amd64 the
# colima one overrode this one, the 1.3 GB archive stayed in the sources and
# make-ova.sh copied it into the OVA disk.
RESTORE_BINFMT=0
VERSION_DEST="$ROOT/live-build/config/includes.chroot/usr/share/zeta/version"
EDITION_DEST="$ROOT/live-build/config/includes.chroot/usr/share/zeta/edition"
cleanup() {
  rm -f "$OLLAMA_DEST"
  rm -f "${COLI_DEST:-}"
  rm -f "$VERSION_DEST" "$EDITION_DEST"
  rm -rf "$PIPER_DEST" "$VOSK_DEST"
  rm -rf "$HYPR_DEST"
  rm -rf "$LS_DEST"
  rm -rf "$REL_DEST"
  if [ "$RESTORE_BINFMT" = 1 ]; then
    colima ssh -- sudo sh -c "echo 1 > $BINFMT/rosetta; echo 0 > $BINFMT/qemu-x86_64" || true
  fi
}
trap cleanup EXIT

# Firefox start page: a copy of the website (site-zetarays/) without external
# resources and with links disabled; when online it switches by itself to
# https://zetarays.org/
# The online site uses Clash Display, whose license does not allow
# redistribution: the images get the copy with Syne (SIL OFL).
FREE_FONT_SITE="$ROOT/.cache/site-free-font"
python3 "$ROOT/tools/site-free-font.py" "$ROOT/site-zetarays" "$FREE_FONT_SITE" \
    || { echo "site copy with free font not generated"; exit 1; }
python3 "$ROOT/tools/gen-firefox-start-page.py" "$FREE_FONT_SITE" \
    "$ROOT/live-build/config/includes.chroot/usr/share/zetarays/start" \
    || { echo "Firefox start page not generated"; exit 1; }

# Same boot theme for the installation disk and the installed system, with
# English text in both: GRUB does not translate theme text, and English is
# the base language of ZETA RAYS (translations live in the apps).
# from scratch every time: files from a previous theme (icons, fonts of other
# sizes) must not remain in the image
rm -rf "${ROOT:?}/live-build/config/includes.chroot/usr/share/grub/themes/zeta"
mkdir -p "$ROOT/live-build/config/includes.chroot/usr/share/grub/themes/zeta"
# the whole folder: fonts (.pf2), the selected-entry highlight and the logo
cp -Rf "$ROOT"/live-build/config/bootloaders/grub-pc/live-theme/. \
      "$ROOT/live-build/config/includes.chroot/usr/share/grub/themes/zeta/"
grep -q 'Starting automatically in' "$ROOT/live-build/config/includes.chroot/usr/share/grub/themes/zeta/theme.txt" \
    || { echo "GRUB theme of the installed system is not the expected one"; exit 1; }

# On a Mac with Apple silicon, amd64 uses the QEMU emulator instead of Rosetta:
# Rosetta does not work in the debootstrap chroot (/proc is missing).
BINFMT=/proc/sys/fs/binfmt_misc
if [ "$ARCH" = "amd64" ] && [ "$(uname -m)" = "arm64" ] && command -v colima >/dev/null; then
  colima ssh -- sudo sh -c "echo 0 > $BINFMT/rosetta; echo 1 > $BINFMT/qemu-x86_64"
  RESTORE_BINFMT=1   # cleanup() restores it on exit
fi

# The version for the image. Hooks run inside the chroot and cannot see the
# repository: they read /usr/share/zeta/version (written here, removed again
# by cleanup()); hook 0100 turns it into /etc/os-release, which is what the
# running system reads. auto/config and the container get it as ZETA_VERSION.
printf '%s\n' "$ZETA_VERSION" > "$VERSION_DEST"
# "full" or "lite": hook 0300 accepts an image without chat models only in lite
printf '%s\n' "$EDITION" > "$EDITION_DEST"

docker run --rm --privileged \
  --platform "linux/$ARCH" \
  -e ZETA_ARCH="$ARCH" \
  -e ZETA_VERSION="$ZETA_VERSION" \
  -e ZETA_IMAGE="$IMAGE" \
  -e ZETA_LITE_DROP="$LITE_DROP" \
  -v "$ROOT/live-build:/src:ro" \
  -v "$OUT:/out" \
  -v "zetarays-cache-$ARCH:/build/cache" \
  debian:trixie bash -euxo pipefail -c '
    apt-get update
    apt-get install -y --no-install-recommends live-build debootstrap ca-certificates xorriso squashfs-tools dosfstools mtools grub-common
    cp -a /src/. /build/ && cd /build
    # a lite image: the files only the chat models use stay out
    for f in $ZETA_LITE_DROP; do rm -f "config/includes.chroot/usr/share/ollama/.ollama/models/$f"; done
    # Bytecode left over from tests on the development computer: it must not
    # end up in the image. It is compiled for a different Python version, is
    # useless, takes up space and confuses anyone reading the system.
    find config/includes.chroot -name __pycache__ -type d -prune -exec rm -rf {} + || true
    find config/includes.chroot -name "*.pyc" -delete || true
    chmod +x auto/config config/hooks/normal/*.hook.chroot config/includes.chroot/usr/local/bin/* config/includes.chroot/usr/lib/live/config/*
    # Version in the boot menu of the installation media (the theme of the
    # installed system is filled in by hook 0100)
    sed -i "s/@VERSION@/$ZETA_VERSION/g" config/bootloaders/grub-pc/live-theme/theme.txt
    if grep -q "@VERSION@" config/bootloaders/grub-pc/live-theme/theme.txt; then echo "GRUB theme: version not filled in"; exit 1; fi
    lb config
    # The boot menu files must be valid GRUB script: a shell-only "||" once
    # made GRUB skip the font line on every boot without anyone noticing.
    for f in $(find config/bootloaders -name "*.cfg"); do
      grub-script-check "$f" || { echo "GRUB syntax error in $f"; exit 1; }
    done
    # amd64 on an ARM Mac runs emulated (Rosetta or QEMU): sometimes python3.13
    # crashes (SIGSEGV) at random while dpkg configures a package, and the
    # whole build failed. If that happens: only the package configuration is
    # repeated («dpkg --configure -a», up to 5 times) and live-build resumes
    # from where it stopped (the stages already done stay marked in
    # .build/). Real errors (nonexistent package, broken hook) show up again
    # the same way and make it fail anyway.
    if ! lb build 2>&1 | tee /out/build-$ZETA_IMAGE.log; then
      for attempt in 1 2 3; do
        echo "=== ZETA RAYS: build interrupted, resume no. $attempt ===" | tee -a /out/build-$ZETA_IMAGE.log
        mount -t proc proc chroot/proc 2>/dev/null || true
        mount -t sysfs sys chroot/sys 2>/dev/null || true
        mount --bind /dev chroot/dev 2>/dev/null || true
        mount --bind /dev/pts chroot/dev/pts 2>/dev/null || true
        for round in 1 2 3 4 5; do
          chroot chroot env DEBIAN_FRONTEND=noninteractive dpkg --configure -a \
            >> /out/build-$ZETA_IMAGE.log 2>&1 && break
          echo "=== dpkg --configure -a: round $round failed, retrying ===" | tee -a /out/build-$ZETA_IMAGE.log
        done
        umount chroot/dev/pts chroot/dev chroot/sys chroot/proc 2>/dev/null || true
        # The hooks delete what they install from (speech and voice caches,
        # Ollama runtime, LocalSend and Hyprland packages). When a hook
        # crashed, live-build runs all the hooks again: put their files back,
        # or the resume fails on a missing cache (amd64, 24 October: a SIGSEGV
        # in hook 0210, then "Vosk is not in the image" three times). Only
        # while the hooks stage is unfinished, so nothing stays in the image.
        if [ ! -e .build/chroot_hooks ] && [ -d chroot/usr/share/zeta ]; then
          for p in vosk-cache piper-cache ollama-runtime.tar.zst colibri-runtime.tar.zst localsend hyprland-patched apt-release pointer-src; do
            [ -e "config/includes.chroot/usr/share/zeta/$p" ] || continue
            rm -rf "chroot/usr/share/zeta/$p"
            cp -a "config/includes.chroot/usr/share/zeta/$p" "chroot/usr/share/zeta/$p"
            echo "=== hook input restored: $p ===" | tee -a /out/build-$ZETA_IMAGE.log
          done
        fi
        if lb build 2>&1 | tee -a /out/build-$ZETA_IMAGE.log; then break; fi
        [ "$attempt" = 3 ] && { echo "=== ZETA RAYS: build failed after 3 resumes ==="; exit 1; }
      done
    fi
    cp -v *.iso /out/zetarays-$ZETA_VERSION-$ZETA_IMAGE.iso
    # the title bars plugin of this image: the upgrade file carries it built
    # (tools/upgrade/make_bundle.py --hyprbars-so; the full image gives it)
    if [ "$ZETA_IMAGE" = "$ZETA_ARCH" ]; then
      cp -v chroot/usr/lib/zeta/hypr/hyprbars.so /out/hyprbars-$ZETA_ARCH.so
      # and the pointer helper of ZETA (hook 0410; make_bundle.py --pointer-bin)
      cp -v chroot/usr/libexec/zeta-pointer /out/zeta-pointer-$ZETA_ARCH
    fi
  '

# --- Final check: the version from VERSION is the one in the image ---
if ! grep -q "ZETA RAYS: version $ZETA_VERSION written to os-release" "$LOG" 2>/dev/null; then
  echo "ERROR: hook 0100 did not write version $ZETA_VERSION into the $ARCH image." >&2
  exit 1
fi

# --- Final check: the title bars carry both hook 0400 patches ---
# (without the first a covered title bar steals the clicks meant for the
# window in front of it; without the second a title-bar drag never snaps)
if ! grep -q "covered title bars fix and snap while dragging applied" "$LOG" 2>/dev/null; then
  echo "ERROR: the $ARCH title bars were built without the overlapping windows fix or the drag snap." >&2
  exit 1
fi
if [ "$LITE" = 0 ] && [ ! -s "$OUT/hyprbars-$ARCH.so" ]; then
  echo "ERROR: out/hyprbars-$ARCH.so missing (the upgrade file needs it)." >&2
  exit 1
fi

# --- Final check: ZETA's pointer helper was built (hook 0410) ---
# (without it ZETA cannot drag, hold a button or a key, or middle-click)
if ! grep -q "zeta-pointer built (drag, hold and release, virtual keyboard)" "$LOG" 2>/dev/null; then
  echo "ERROR: the $ARCH image has no zeta-pointer (hook 0410)." >&2
  exit 1
fi
if [ "$LITE" = 0 ] && [ ! -s "$OUT/zeta-pointer-$ARCH" ]; then
  echo "ERROR: out/zeta-pointer-$ARCH missing (the upgrade file needs it)." >&2
  exit 1
fi

# --- Final check: the installer must be able to start ---
# Without the branding logo, Calamares exits immediately with an error and the
# user clicks "Install" with nothing happening. It really happened: the path in
# the hook had been left at the old name. Here we check that the file is there.
if ! grep -q "ZETA RAYS: installer logo generated" "$LOG" 2>/dev/null; then
  echo "ERROR: installer logo missing from the $ARCH image." >&2
  echo "       Calamares would not start: «Install» would do nothing." >&2
  exit 1
fi

# --- Final check: secure boot must be in the image ---
# With shim, live-build also puts mm<arch>.efi (the key manager) in EFI/boot.
# If it is missing, the ISO does not boot on computers with Secure Boot
# enabled and the user is stuck without understanding why: better to fail here.
# live-build installs the signed packages by itself in the final stage, uses
# them and removes them; shim ends up in EFI/boot/boot<arch>.efi, so there is
# NO «shim*.efi» file to look for: the reliable signal is the line it prints.
if ! grep -q "UEFI Secure Boot support enabled" "$LOG" 2>/dev/null; then
  echo "ERROR: secure boot not enabled in the $ARCH image." >&2
  echo "       On computers with Secure Boot enabled the ISO would not boot." >&2
  exit 1
fi
echo "Secure boot: enabled (signed shim as boot loader)"

# --- Final check: the image must contain the AI engine ---
# Better a build that fails than an image shipped with a mute ZETA.
if ! grep -q "ZETA RAYS: Ollama runtime installed" "$LOG" 2>/dev/null; then
  echo "ERROR: the Ollama runtime does not appear to be installed in the $ARCH image." >&2
  echo "       The AI would not work. Build considered failed." >&2
  exit 1
fi
# (lite: none of them may be there, and the hook must have said it is lite)
for model in $CHAT_MODELS; do
  if grep -q "ZETA RAYS: model $model present in the image" "$LOG" 2>/dev/null; then where=in; else where=out; fi
  if [ "$LITE" = 0 ] && [ "$where" = out ]; then
    echo "ERROR: the AI model $model is not in the $ARCH image." >&2
    exit 1
  fi
  if [ "$LITE" = 1 ] && [ "$where" = in ]; then
    echo "ERROR: the AI model $model is in the lite $ARCH image." >&2
    exit 1
  fi
done
if [ "$LITE" = 1 ] && ! grep -q "ZETA RAYS: lite image" "$LOG" 2>/dev/null; then
  echo "ERROR: hook 0300 did not build the $ARCH image as lite." >&2
  exit 1
fi
# (lite: the installer warns below 3.5 GiB of RAM, not below the AI's 7)
if [ "$LITE" = 1 ] && ! grep -q "ZETA RAYS: lite installer asks for 3.5 GiB of RAM" "$LOG" 2>/dev/null; then
  echo "ERROR: hook 0100 did not set the lite installer's memory requirement in $ARCH." >&2
  exit 1
fi

# --- Final check: the installer installs GRUB from the medium only ---
if ! grep -q "ZETA RAYS: installer boot loader step uses the installation medium only" "$LOG" 2>/dev/null; then
  echo "ERROR: the installer's boot loader step was not replaced in $ARCH (installs would fail with the network up)." >&2
  exit 1
fi

# --- Final check: ZETA's voice (natural synthesis and recognition) ---
for line in "ZETA RAYS: natural voice (Piper) installed" "ZETA RAYS: natural voices (Kokoro" "if_sara (" \
            "ZETA RAYS: vosk (python) installed" \
            "ZETA RAYS: speech model model-it installed" "ZETA RAYS: speech model model-en installed"; do
  if ! grep -q "$line" "$LOG" 2>/dev/null; then
    echo "ERROR: «$line» not found in the $ARCH log: ZETA would not speak or listen." >&2
    exit 1
  fi
done

# --- Final check: no packages left to upgrade (apt update + upgrade) ---
if ! grep -q "ZETA RAYS: packages upgraded, still upgradable: 0" "$LOG" 2>/dev/null; then
  echo "ERROR: the package upgrade (hook 9990) does not appear to have completed in $ARCH." >&2
  exit 1
fi

echo "ISO ready: $OUT/$ISO_NAME"
