#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Downloads the local AI models shipped with ZETA RAYS from the official
# Ollama registry into the folder that ends up in the image.
#
# The (small) manifest of each model is pinned in the repository
# (includes.chroot/usr/share/zeta/ai-models/<name>/<tag>, also in the image):
# only the missing files are downloaded, every file must match the SHA-256
# digest written there, and the manifest is then copied into Ollama's store.
# The work is done by intelligence/model_store.py, the same code a lite
# system uses to download them at its first start. The models (gigabytes)
# are not in the repository: GitHub does not accept files that large.
#
# The models and why they were chosen: docs/AI.md ("Choosing the model");
# which one a computer uses: /usr/lib/zeta/intelligence/models.py.
#
#   tools/download-ai-model.sh        (build.sh calls it, except for a lite image)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IC="$ROOT/live-build/config/includes.chroot"
# name:tag of every chat model in the image (keep in step with models.py;
# build.sh and tools/upgrade/make_bundle.py read this line)
MODELS="qwen3:4b-instruct granite4.2:3b"

# The Python of python.org on a Mac has no certificates of its own until its
# "Install Certificates" step: the system's list is used instead.
if [ -z "${SSL_CERT_FILE:-}" ] && [ -s /etc/ssl/cert.pem ]; then export SSL_CERT_FILE=/etc/ssl/cert.pem; fi
# shellcheck disable=SC2086
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$IC/usr/lib/zeta" python3 -m intelligence.model_store fetch \
    --store "$IC/usr/share/ollama/.ollama/models" $MODELS
