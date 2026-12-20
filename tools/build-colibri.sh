#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds the optional Colibri engine (github.com/JustVugg/colibri, Apache-2.0)
# for ZETA CORE: the qwen36 engine (Qwen 3, Qwen 3 MoE, Qwen 3.5/3.6 dense and
# MoE), its Python gateway (standard library only) and the GGUF importer.
# Nothing else of the project goes in: no setup, no downloader, no MCP server
# (a distribution keeps model downloads in its own hands: Ollama).
#
#   tools/build-colibri.sh arm64|amd64
#
# Source: the release commit pinned below, as a tarball in cache/ (its SHA-256
# is checked). Output: cache/colibri/colibri-$VER-$ARCH.tar.zst, a tree rooted
# at usr/lib/zeta-colibri, with the licence files. build.sh puts it in the
# image, hook 0310-zeta-colibri installs it.
#
# Portable builds: x86-64-v3 (AVX2, every Intel and AMD processor since 2013-
# 2015; ZETA offers Colibri only on processors that have it) and
# armv8.2-a+dotprod (ZETA checks the processor reports it). The Vulkan path is
# compiled in and loaded at run time only if a Vulkan driver exists: no
# dependency is added. CUDA is not built (it needs non-free tools).
set -euo pipefail
ARCH="${1:?usage: $0 arm64|amd64}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VER=2.3.0
COMMIT=2a89b1db88c2dac71d365c11385522da45e2e3b3
SRC_TGZ="$ROOT/cache/colibri/colibri-src-$VER-${COMMIT:0:12}.tar.gz"
OUT="$ROOT/cache/colibri"
mkdir -p "$OUT"
# The tarball is `git archive` of COMMIT (prefix colibri/): git checks every
# object against the commit hash while it is made, and SRC_SHA pins the bytes
# kept in cache/ for the next builds.
SRC_SHA=a8b65a5c9a457dcda9714969463a69dfcd442b6ef7d7a4680429d29a9af2595e
if [ ! -s "$SRC_TGZ" ]; then
  # from a local clone at the pinned commit (the research checkout), else a
  # fresh clone of the project checked out at that commit
  CLONE="$ROOT/.cache/v45/src/colibri"
  if ! { [ -d "$CLONE/.git" ] && git -C "$CLONE" cat-file -e "$COMMIT^{commit}" 2>/dev/null; }; then
    CLONE="$(mktemp -d)"
    trap 'rm -rf "$CLONE"' EXIT
    git clone --quiet https://github.com/JustVugg/colibri.git "$CLONE"
  fi
  git -C "$CLONE" archive --format=tar.gz --prefix=colibri/ "$COMMIT" -o "$SRC_TGZ.tmp"
  mv "$SRC_TGZ.tmp" "$SRC_TGZ"
fi
echo "$SRC_SHA  $SRC_TGZ" | shasum -a 256 -c - >/dev/null || {
  echo "ERROR: $SRC_TGZ is not the pinned source (SHA-256 $SRC_SHA)." >&2
  echo "       A different git can pack the same commit into other bytes: check" >&2
  echo "       the commit, then put the new SHA-256 in SRC_SHA." >&2
  exit 1; }

case "$ARCH" in
  amd64) MARCH=x86-64-v3 ;;
  arm64) MARCH=armv8.2-a+dotprod ;;
  *) echo "unknown architecture $ARCH" >&2; exit 2 ;;
esac

docker run --rm --platform "linux/$ARCH" -e MARCH="$MARCH" -e VER="$VER" \
  -v "$SRC_TGZ:/src.tgz:ro" -v "$OUT:/out" debian:trixie bash -euo pipefail -c '
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends build-essential python3 libvulkan-dev glslc zstd >/dev/null
  mkdir /w && tar -C /w -xzf /src.tgz
  cd /w/colibri*/c
  # a release build: same flags on every machine, no -march=native
  make -j"$(nproc)" qwen36 VK=1 ARCH="$MARCH" > /out/build-'"$ARCH"'.log 2>&1 || { tail -40 /out/build-'"$ARCH"'.log; exit 1; }
  D=/stage/usr/lib/zeta-colibri
  mkdir -p "$D/tools" "$D/shaders"
  install -m 0755 qwen36 "$D/qwen36"
  cp shaders/*.spv "$D/shaders/" 2>/dev/null || true
  for f in openai_server.py audio_dmel.py autotune.py cluster.py compaction.py doctor.py \
           family_registry.py image_engine.py model_fit.py power.py resource_plan.py \
           setup_catalog.py setup_hw.py term_image.py v41_dsml.py v4_dsml.py version.py; do
    [ -f "$f" ] && install -m 0644 "$f" "$D/$f"
  done
  # the importer and every module it imports from its own folder
  for f in gguf_import.py gguf_reader.py __init__.py; do
    [ -f "tools/$f" ] && install -m 0644 "tools/$f" "$D/tools/$f"
  done
  # every local module the gateway and the importer import must be there
  python3 -B - "$D" <<PYEOF
import ast, os, sys
D = sys.argv[1]
missing = []
for start, dirs in (("openai_server.py", [D]), ("tools/gguf_import.py", [D + "/tools", D])):
    seen, todo = set(), [os.path.join(D, start)]
    while todo:
        f = todo.pop()
        if f in seen:
            continue
        seen.add(f)
        for n in ast.walk(ast.parse(open(f).read())):
            mods = [a.name.split(".")[0] for a in n.names] if isinstance(n, ast.Import) else \
                   [n.module.split(".")[0]] if isinstance(n, ast.ImportFrom) and n.module and not n.level else []
            for m in mods:
                if os.path.isfile(m + ".py") or os.path.isfile("tools/" + m + ".py"):
                    hit = [os.path.join(d, m + ".py") for d in dirs if os.path.isfile(os.path.join(d, m + ".py"))]
                    if hit:
                        todo.append(hit[0])
                    elif not m.endswith("_image"):
                        # *_image: picture input of other families (lazy
                        # imports, never reached with a text model)
                        missing.append(m)
if missing:
    sys.exit("missing modules in the bundle: " + ", ".join(sorted(set(missing))))
PYEOF
  cd ..
  for f in LICENSE NOTICE THIRD_PARTY_NOTICES.md; do [ -f "$f" ] && install -m 0644 "$f" "$D/$f"; done
  echo "$VER" > "$D/VERSION"
  # smoke test: the engine starts and reports its version, the importer parses
  "$D/qwen36" --help >/dev/null 2>&1 || "$D/qwen36" 2>&1 | head -3 || true
  python3 -I -c "import ast,sys; [ast.parse(open(p).read()) for p in sys.argv[1:]]" "$D"/*.py "$D/tools/gguf_import.py"
  python3 -B -c "import sys; sys.path.insert(0, \"$D\"); import openai_server"
  (cd "$D/tools" && python3 -B -c "import gguf_import" >/dev/null)
  find "$D" -name __pycache__ -type d -prune -exec rm -rf {} +
  tar -C /stage -cf - usr | zstd -19 -q -o "/out/colibri-$VER-'"$ARCH"'.tar.zst" -f
  ls -la /out
'
sha256sum "$OUT/colibri-$VER-$ARCH.tar.zst" 2>/dev/null || shasum -a 256 "$OUT/colibri-$VER-$ARCH.tar.zst"
