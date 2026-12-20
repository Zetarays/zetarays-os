#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# The optional model of search by meaning (5.0): granite-embedding:278m
# (IBM, Apache-2.0, multilingual, 563 MB), in Ollama's layout.
#
# In the image by default (5.0 release decision), in the lite image too (6.0:
# everything but the chat works offline there): ZETA_SEMANTIC_MODEL=yes
# (environment, or the default below) puts it into the image's Ollama store;
# "no" leaves it out and removes a copy left there by an earlier build, and
# the user downloads it in Settings › AI.
#
# The manifest is pinned in includes.chroot/usr/share/zeta/ai-models and every
# file must match the SHA-256 digest written in it (intelligence/model_store.py,
# like tools/download-ai-model.sh). A copy already verified on this computer
# (.cache/v50/models-dl/store, or SEMANTIC_LOCAL) is used first, as a hard
# link when possible: nothing is downloaded twice.
#
#   tools/download-embedding-model.sh        (build.sh calls it)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IC="$ROOT/live-build/config/includes.chroot"
SHIP="${ZETA_SEMANTIC_MODEL:-yes}"
MODEL="granite-embedding:278m"
M="$IC/usr/share/ollama/.ollama/models"
LOCAL="${SEMANTIC_LOCAL:-$ROOT/.cache/v50/models-dl/store}"
store() { PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$IC/usr/lib/zeta" python3 -m intelligence.model_store "$@"; }

if [ "$SHIP" != "yes" ]; then
    # not in this image: nothing of it may stay from an earlier build (a blob
    # another pinned model also uses stays)
    for f in $(store exclusive "$MODEL"); do
        rm -f "$M/$f"
    done
    rmdir "$M/manifests/registry.ollama.ai/library/${MODEL%%:*}" 2>/dev/null || true
    echo "search by meaning: model not in the image (ZETA_SEMANTIC_MODEL=$SHIP; Settings › AI downloads it)"
    exit 0
fi

if [ -z "${SSL_CERT_FILE:-}" ] && [ -s /etc/ssl/cert.pem ]; then export SSL_CERT_FILE=/etc/ssl/cert.pem; fi
store fetch --store "$M" --local "$LOCAL" "$MODEL"
echo "search by meaning: $MODEL in the image (digests verified)"
