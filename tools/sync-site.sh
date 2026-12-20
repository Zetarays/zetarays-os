#!/bin/bash
# Puts the delivery's README.txt and SHA256SUMS into the site (the page links
# look for them next to index.html), writes the sizes and SHA-256 checksums
# of the four images, the two lite ISOs (6.0) and the two upgrade files into
# index.html (tools/site-downloads.py) and exports the site to the Desktop.
# The same SHA256SUMS is left in the delivery folder, signed (SHA256SUMS.gpg):
# both are published in releases/VERSION/, where Settings › Recovery looks
# for the image.
# The version (image names, delivery folder) comes from the VERSION file.
# Running it again gives the same result.
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="$(tr -d '[:space:]' < "$ROOT/VERSION")"
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+(\.[0-9]+)?$ ]] || { echo "VERSION missing or invalid: '$VERSION'" >&2; exit 1; }
DS="${ZETA_DELIVERY_DIR:-$HOME/Desktop/ZETA RAYS $VERSION}"
SITE="$ROOT/site-zetarays"
cd "$DS"
# The upgrade files (tools/make-upgrade.sh writes them to out/) are published
# next to the images: copy them into the delivery folder if they are not there
for a in amd64 arm64; do
    f="zetarays-$VERSION-upgrade-$a.run"
    for g in "$f" "$f.sha256"; do
        if [ ! -e "$g" ] && [ -e "$ROOT/out/$g" ]; then
            cp -f "$ROOT/out/$g" ".$g.partial" && mv -f ".$g.partial" "$g"
            echo "copied $g from out/"
        fi
    done
done
python3 "$ROOT/tools/site-downloads.py" "$SITE/index.html" "$DS" "$VERSION"
: > "$SITE/SHA256SUMS"
for a in amd64.iso arm64.iso amd64.ova arm64.ova amd64-lite.iso arm64-lite.iso upgrade-amd64.run upgrade-arm64.run; do
    case "$a" in *-lite.iso) [ -e "zetarays-$VERSION-$a.sha256" ] || continue ;; esac
    cat "zetarays-$VERSION-$a.sha256" >> "$SITE/SHA256SUMS"
done
cp -f "$SITE/SHA256SUMS" SHA256SUMS
# Settings › Recovery refuses an unsigned list: SHA256SUMS.gpg is published
# next to it (the private key is read where it is kept, never copied)
python3 "$ROOT/tools/apt/sign-sums.py" SHA256SUMS
cp -f README.txt "$SITE/README.txt"
rsync -a --delete --exclude index-original.html --exclude .DS_Store --exclude SITE-NOTES.txt --exclude /texts/ "$SITE/" "$DS/site-zetarays.org/"
# Since 5.0 the screenshots page and its pictures are in the site source
# (site-zetarays/screenshots/), so the rsync above exports them too.
echo "site exported with README.txt, SHA256SUMS (signed), sizes and checksums ($VERSION)"
