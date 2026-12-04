#!/bin/bash
# Puts the delivery's README.txt and SHA256SUMS into the site (the page links
# look for them next to index.html), writes the sizes and SHA-256 checksums
# of the four images and the two upgrade files into index.html
# (tools/site-downloads.py) and exports the site to the Desktop.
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
for a in amd64.iso arm64.iso amd64.ova arm64.ova upgrade-amd64.run upgrade-arm64.run; do
    cat "zetarays-$VERSION-$a.sha256" >> "$SITE/SHA256SUMS"
done
cp -f README.txt "$SITE/README.txt"
rsync -a --delete --exclude index-original.html --exclude .DS_Store "$SITE/" "$DS/site-zetarays.org/"
# The screenshots page exists only on the server (a copy is kept in
# seo-zetarays/original-live): export it too, with the newest wallpapers added,
# so uploading this folder also brings that page up to date.
SHOTS="$ROOT/seo-zetarays/original-live/screenshots"
if [ -f "$SHOTS/index.html" ]; then
    rsync -a --delete --exclude .DS_Store "$SHOTS/" "$DS/site-zetarays.org/screenshots/"
    python3 - "$ROOT/seo-zetarays/tools" "$DS/site-zetarays.org/screenshots/index.html" <<'EOF'
import re
import sys
sys.path.insert(0, sys.argv[1])
import build_optimized
page = build_optimized.add_new_wallpapers(open(sys.argv[2], encoding="utf-8").read())
# no dashes in the captions: "Blue · default accent, ..."
page = re.sub(r"(<figcaption><span>[^<]+</span>) – ", r"\1 · ", page)
with open(sys.argv[2], "w", encoding="utf-8") as f:
    f.write(page)
EOF
    echo "site: screenshots page exported with the newest wallpapers"
fi
echo "site exported with README.txt, SHA256SUMS, sizes and checksums ($VERSION)"
