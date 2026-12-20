#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds the four ZETA RAYS images and copies them to the release folder.
# The version (image names, delivery folder) comes from the VERSION file.
# LITE=1: also the two lite ISOs (no chat model inside, 6.0), after the four.
#
# Rules, learned the hard way:
#  - ALWAYS start from scratch. Previously, if an arm64 ISO already existed it
#    was silently reused: all it took was a failed manual delete, and an old
#    image shipped next to three new ones.
#  - stop at the first error. Previously a failed OVA was merely noted, and
#    the release step copied the others, leaving the old OVA on the Desktop.
#  - release only if all four succeeded, and every copy is compared with the
#    original.
set -uo pipefail
# The path is derived from this script's location instead of being
# hard-coded: that way the working folder on the Mac can be renamed
# without breaking anything.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/out"
VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION" 2>/dev/null)"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || { echo "VERSION missing or invalid: '$VERSION'" >&2; exit 1; }
DEST="${ZETA_DELIVERY_DIR:-$HOME/Desktop/ZETA RAYS $VERSION}"
P="zetarays-$VERSION"
IMAGES="$P-arm64.iso $P-arm64.ova $P-amd64.iso $P-amd64.ova"
case "${LITE:-0}" in
    0) ;;
    1) IMAGES="$IMAGES $P-arm64-lite.iso $P-amd64-lite.iso" ;;
    *) echo "LITE must be 0 or 1, not '$LITE'" >&2; exit 1 ;;
esac
log() { echo "[$(date '+%H:%M:%S')] $*"; }
fail() { log "FAILED: $* — no release, the folder on the Desktop is left as it was"; exit 1; }

# the Software Update packages the build makes next to the images (step 2b),
# in out/debs-VERSION, the folder tools/make-apt-repo.py reads by default;
# the repository's zeta-rays-release is VERSION~update (make-zeta-debs.py)
DEBS="debs-$VERSION/zeta-rays-release_${VERSION}~update_all.deb debs-$VERSION/zeta-rays-desktop_${VERSION}_arm64.deb"
DEBS="$DEBS debs-$VERSION/zeta-rays-desktop_${VERSION}_amd64.deb"

# "deliver": only copies to the Desktop the images already built and
# checked in out/ (after a build with BUILD_ONLY=1); the packages must be there too
if [ "${1:-}" = deliver ]; then
    for f in $IMAGES $DEBS; do
        [ -s "$OUT/$f" ] || fail "$f missing in out/"
    done
    SKIP_BUILD=1
else
    SKIP_BUILD=0
fi

# 1) no build in progress, no old images lying around
if [ "$SKIP_BUILD" = 1 ]; then :; elif pgrep -f "build.sh (arm64|amd64)" >/dev/null || pgrep -f "make-ova.sh" >/dev/null; then
    fail "a build is already in progress"
fi
if [ "$SKIP_BUILD" = 0 ]; then
for f in $IMAGES $P-arm64-lite.iso $P-amd64-lite.iso $P-arm64.vmdk $P-amd64.vmdk; do
    rm -f "$OUT/$f"
done
log "out/ folder cleaned: starting from scratch"

# 2) the four images, in order; each one must succeed
log "building the arm64 ISO"
LITE=0 "$ROOT/build.sh" arm64 > "$OUT/run-arm64.log" 2>&1 || fail "arm64 ISO (see run-arm64.log)"
log "arm64 ISO ready ($(du -h "$OUT/$P-arm64.iso" | cut -f1))"

# Colima's virtual disk does not give freed space back on its own: after the
# amd64 build the Mac was left with a couple of GB and the OVA export failed
# with a full disk. The space is given back before each OVA.
free_space() {
    command -v colima >/dev/null && colima ssh -- sudo fstrim -a >/dev/null 2>&1 || true
    log "free space: $(df -h "$OUT" | awk 'NR==2{print $4}')"
}

free_space
log "creating the arm64 OVA"
ZETA_ARCH=arm64 "$ROOT/tools/make-ova.sh" > "$OUT/run-ova-arm64.log" 2>&1 || fail "arm64 OVA (see run-ova-arm64.log)"
log "arm64 OVA ready ($(du -h "$OUT/$P-arm64.ova" | cut -f1))"

free_space
log "building the amd64 ISO"
LITE=0 "$ROOT/build.sh" amd64 > "$OUT/run-amd64.log" 2>&1 || fail "amd64 ISO (see run-amd64.log)"
log "amd64 ISO ready ($(du -h "$OUT/$P-amd64.iso" | cut -f1))"

free_space
log "creating the amd64 OVA"
ZETA_ARCH=amd64 "$ROOT/tools/make-ova.sh" > "$OUT/run-ova-amd64.log" 2>&1 || fail "amd64 OVA (see run-ova-amd64.log)"
log "amd64 OVA ready ($(du -h "$OUT/$P-amd64.ova" | cut -f1))"

if [ "${LITE:-0}" = 1 ]; then
    for arch in arm64 amd64; do
        free_space
        log "building the $arch lite ISO"
        LITE=1 "$ROOT/build.sh" "$arch" > "$OUT/run-$arch-lite.log" 2>&1 || fail "$arch lite ISO (see run-$arch-lite.log)"
        log "$arch lite ISO ready ($(du -h "$OUT/$P-$arch-lite.iso" | cut -f1))"
    done
fi

for f in $IMAGES; do
    [ -s "$OUT/$f" ] || fail "$f missing"
done

# 2b) the Software Update packages (docs/UPDATES.md, B) with the title bars
#    plugin and ZETA's pointer helper these builds just left in out/;
#    make-zeta-debs.py stops when one is missing
log "building the Software Update packages"
rm -rf "$OUT/debs-$VERSION"
python3 "$ROOT/tools/make-zeta-debs.py" --desktop-dep --built "$OUT" --out "$OUT/debs-$VERSION" \
    > "$OUT/run-debs.log" 2>&1 || fail "Software Update packages (see run-debs.log)"
for f in $DEBS; do
    [ -s "$OUT/$f" ] || fail "$f missing (see run-debs.log)"
done
log "Software Update packages ready in $OUT/debs-$VERSION"

fi   # end of the build (skipped with "deliver")

# With BUILD_ONLY=1 we stop here: the images stay in out/ for the full
# check, and are released later with: tools/build-all.sh deliver
if [ "${BUILD_ONLY:-0}" = 1 ]; then
    log "BUILT — not released: run the full check first (images in $OUT)"
    exit 0
fi

# 3) release: copy under a temporary name and then rename, so an interruption
#    never leaves a half-written file on the Desktop; the Software Update
#    packages go to DEST/debs-VERSION (make-apt-repo.py --debs that folder)
mkdir -p "$DEST/debs-$VERSION"
for f in $IMAGES $DEBS; do
    # an APFS clone (cp -c) takes no extra space on the same disk: 31 GB of
    # images otherwise; a plain copy when the Desktop is on another volume
    part="$DEST/$(dirname "$f")/.$(basename "$f").partial"
    rm -f "$part"
    cp -c "$OUT/$f" "$part" 2>/dev/null || cp -f "$OUT/$f" "$part" || fail "copying $f"
    if [ "$(stat -f%z "$OUT/$f")" != "$(stat -f%z "$part")" ]; then
        rm -f "$part"; fail "incomplete copy of $f"
    fi
    mv -f "$part" "$DEST/$f"
    log "copied $f"
done
log "DONE — ZETA RAYS $VERSION images in $DEST, Software Update packages in $DEST/debs-$VERSION"
ls -la "$DEST"
