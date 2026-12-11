#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# The optional model of search by meaning (5.0): granite-embedding:278m
# (IBM, Apache-2.0, multilingual, 563 MB), in Ollama's layout.
#
# In the image by default (5.0 release decision): ZETA_SEMANTIC_MODEL=yes
# (environment, or the default below) puts it into the image's Ollama store;
# "no" leaves it out and removes a copy left there by an earlier build, and
# the user downloads it in Settings › AI.
#
# The manifest is pinned in tools/data/granite-embedding-278m.manifest.json
# and every file must match the SHA-256 digest written in it. A copy already
# verified on this computer (.cache/v50/models-dl/store, or SEMANTIC_LOCAL)
# is used first, as a hard link when possible: nothing is downloaded twice.
#
#   tools/download-embedding-model.sh        (build.sh calls it)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SHIP="${ZETA_SEMANTIC_MODEL:-yes}"
PIN="$ROOT/tools/data/granite-embedding-278m.manifest.json"
M="$ROOT/live-build/config/includes.chroot/usr/share/ollama/.ollama/models"
MANIFEST="$M/manifests/registry.ollama.ai/library/granite-embedding/278m"
LOCAL="${SEMANTIC_LOCAL:-$ROOT/.cache/v50/models-dl/store}"
REGISTRY="https://registry.ollama.ai/v2/library/granite-embedding/blobs"

digests() {
    python3 -c "
import json,sys
m=json.load(open(sys.argv[1]))
print(m['config']['digest'])
for l in m['layers']: print(l['digest'])" "$PIN"
}
sha() { shasum -a 256 "$1" | cut -d' ' -f1; }

if [ "$SHIP" != "yes" ]; then
    # not in this image: nothing of it may stay from an earlier build
    rm -f "$MANIFEST"
    rmdir "$(dirname "$MANIFEST")" 2>/dev/null || true
    for d in $(digests); do
        # a blob another model of the image also uses stays
        grep -rqs "$d" "$M/manifests" || rm -f "$M/blobs/${d/:/-}"
    done
    echo "search by meaning: model not in the image (ZETA_SEMANTIC_MODEL=$SHIP; Settings › AI downloads it)"
    exit 0
fi

mkdir -p "$M/blobs" "$(dirname "$MANIFEST")"
for d in $(digests); do
    f="$M/blobs/${d/:/-}"
    if [ -s "$f" ] && [ "$(sha "$f")" = "${d#sha256:}" ]; then continue; fi
    rm -f "$f"
    l="$LOCAL/blobs/${d/:/-}"
    if [ -s "$l" ] && [ "$(sha "$l")" = "${d#sha256:}" ]; then
        ln "$l" "$f" 2>/dev/null || cp -X "$l" "$f"
        continue
    fi
    echo "downloading granite-embedding:278m ${d:0:19}…"
    curl -fL --retry 5 --retry-delay 3 -o "$f.partial" "$REGISTRY/$d"
    [ "$(sha "$f.partial")" = "${d#sha256:}" ] || { rm -f "$f.partial"; echo "wrong digest for $d" >&2; exit 1; }
    mv "$f.partial" "$f"
done
cp "$PIN" "$MANIFEST"
echo "search by meaning: granite-embedding:278m in the image (digests verified)"
