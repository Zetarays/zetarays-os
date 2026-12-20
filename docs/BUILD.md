# Building the ZETA RAYS OS images

## Requirements

- Docker (on a Mac: Colima, `colima start --memory 16 --cpu 8`).
- About 40 GB of free disk space.
- For the OVA: VirtualBox (`VBoxManage`).
- Network: the first build downloads the Debian packages and the large files
  listed below; Flathub must be reachable.

On an Apple Silicon Mac the amd64 image is built under emulation (`build.sh`
switches Colima from Rosetta to QEMU for the build and back afterwards). It
needs free memory on the Mac itself: shut down test virtual machines before an
amd64 build. Giving Colima more than about 16 GB makes things worse, not
better.

## Version

The release version (e.g. `2.1`) is written in ONE place: the `VERSION` file
at the top of the repository. To make a new release, change that file and add
its section at the top of `CHANGELOG.md`; nothing else holds the number.

How it reaches every place that shows it:

- **Build scripts** (`build.sh`, `tools/build-all.sh`, `tools/make-ova.sh`,
  the `tools/vm-*.sh`/`tools/vbox-*.sh` helpers, `tools/gen-readme.py`,
  `tools/gen-release-notes.py`, `tools/sync-site.sh`) read `VERSION` directly:
  image names `zetarays-<VERSION>-<arch>.{iso,ova}` (and the lite
  `zetarays-<VERSION>-<arch>-lite.iso`), the OVA name and product
  version, the delivery folder `~/Desktop/ZETA RAYS <VERSION>`.
- **live-build**: `build.sh` passes it to the container as `ZETA_VERSION`
  (`auto/config` uses it for the ISO volume label and image name) and writes
  it into the image as `/usr/share/zeta/version` before `lb build` (removed
  from the source tree again when the build ends). Hooks run inside the
  chroot and cannot see the repository, so they read that file.
- **Hook 0100** writes it into `/etc/os-release` (`VERSION_ID`, `VERSION`,
  `PRETTY_NAME`), `/etc/issue`, `/etc/issue.net` and `/etc/motd`, and fills
  the `@VERSION@` placeholders of the installer branding
  (`etc/calamares/branding/zeta/branding.desc`) and of the installed GRUB
  theme. The GRUB theme of the installation media
  (`bootloaders/grub-pc/live-theme/theme.txt`) is filled in by `build.sh`
  inside the container. Hook 0600 (license documents) reads
  `/etc/os-release`; hook 9000 (`.disk/info`) reads `ZETA_VERSION` or the
  version file.
- **The running system** never hard-codes it: Settings > About, ZETA's
  system information, the terminal greeting, fastfetch, `zeta system`,
  `zeta-diagnostics` and the HTTP User-Agent (`system/release.py`) read
  `/etc/os-release`.
- **The website** (`site-zetarays/index.html`) is static: its download links
  and version text are updated by hand for each release; the sizes and
  SHA-256 checksums of the four images and the two upgrade files are written
  by `tools/sync-site.sh` (through `tools/site-downloads.py`) from the
  delivery folder at release time.

`python3 tools/check-version.py` (also run by CI) fails if a stale version is
left anywhere (image names, `releases/X.Y` links, "ZETA RAYS X.Y", "OS X.Y")
outside the history sections of `CHANGELOG.md`; the build stops if hook 0100
did not write the version from `VERSION` into the image.

## Commands

```bash
./build.sh arm64          # arm64 ISO -> out/zetarays-<VERSION>-arm64.iso
./build.sh amd64          # amd64 ISO -> out/zetarays-<VERSION>-amd64.iso
LITE=1 ./build.sh amd64   # lite ISO -> out/zetarays-<VERSION>-amd64-lite.iso
ZETA_ARCH=arm64 tools/make-ova.sh    # OVA from the ISO just built
tools/build-all.sh        # all four images, in order, stopping at the first error
LITE=1 tools/build-all.sh # the four images, then the two lite ISOs
```

`tools/build-all.sh` always starts from scratch and copies the four images
to the delivery folder (`~/Desktop/ZETA RAYS <VERSION>`, or `$ZETA_DELIVERY_DIR`)
only if all of them were built. `tools/gen-readme.py` writes the README.txt of
that folder from `docs/README.txt.in`, filling in the version, sizes,
checksums and the kernel version.

### The lite image (6.0)

`LITE=1` builds an ISO without the chat models (qwen3:4b-instruct 2.50 GB and
granite4.2:3b 2.24 GB, 4.74 GB in all): 3.6 GB (amd64) or 3.7 GB (arm64) to
download instead of 8.2 or 8.4 GB (measured on the 6.0 images). There is no lite OVA. The
build does not download the chat models for it; the container deletes from
its copy of the sources the files that only those models use (the list comes
from `python3 -m intelligence.model_store exclusive`), and hook 0300 accepts
an image without a chat model only when `/usr/share/zeta/edition` (written by
`build.sh`, `full` or `lite`) says `lite`. The build fails if a chat model
ends up in a lite image. In a lite image hook 0100 also lowers the
installer's memory warning (`requiredRam` in
`etc/calamares/modules/welcome.conf`) from 7 to 3.5 GiB: README.md asks
4 GB without the local AI, and a 4 GB computer reports 3.6 to 3.9 GiB.

Everything else stays, so that a lite system installed offline works in full
except the chat: the voices (Piper 328 MB, Kokoro 115 MB, Kitten 91 MB, Vosk
100 MB) and granite-embedding:278m (563 MB, search by meaning). At the first
start ZETA offers to download her brain (docs/AI.md, "The lite image"),
except on a computer where no chat model fits in memory (4 GB): there
she says that her AI needs 8 GB, and `zeta --doctor` reports one line
about it instead of errors (`intelligence/brain.py`, `fits`).

## What the build downloads (and checks)

These files are not in the repository because they are too large or generated:

| File | Source | Check |
|---|---|---|
| AI models qwen3:4b-instruct (2.5 GB) and granite4.2:3b (2.2 GB); not for a lite image | official Ollama registry (`tools/download-ai-model.sh`) | manifests pinned in `includes.chroot/usr/share/zeta/ai-models` (also in the image), SHA-256 of every file (`intelligence/model_store.py`) |
| Ollama runtime, version pinned in `tools/data/ollama.json` (`cache/ollama-linux-<arch>.tar.zst`) | GitHub, official Ollama releases | SHA-256 pinned in `tools/data/ollama.json` (from the release's `sha256sum.txt`); the build stops on a mismatch |
| Natural voice: Piper 2023.11.14-2, voices Paola and Serena (it) and Lessac (en) | GitHub and Hugging Face (`tools/download-voice.sh`) | SHA-256 pinned in the script |
| Kokoro v1.0 (int8 model and voices, Sara) | kokoro-onnx release `model-files-v1.0` (`tools/download-voice.sh`) | SHA-256 pinned in the script |
| Kitten TTS 2 Mini (model, vocabulary, it/en voices) | Hugging Face, revision `8e89ae2a` (`tools/download-kitten.sh`) | SHA-256 pinned in the script |
| granite-embedding:278m (search by meaning; `ZETA_SEMANTIC_MODEL=no` leaves it out) | Ollama registry (`tools/download-embedding-model.sh`) | manifest pinned in `includes.chroot/usr/share/zeta/ai-models`, SHA-256 of every file |
| Colibri 2.3.0 (optional ZETA CORE engine) | GitHub, release commit pinned in `tools/build-colibri.sh` | `git archive` of the pinned commit (git checks every object), then the tarball's SHA-256 pinned in the script |
| Speech recognition: Vosk models (it, en) and Python packages | alphacephei.com and PyPI (`tools/download-voice.sh`) | SHA-256 pinned for the models; exact versions and PyPI SHA-256 for the packages (`tools/data/vosk-requirements.txt`, pip `--require-hashes`); the build installs without network |
| LocalSend (ZETA Share) | official LocalSend releases | SHA-256 pinned in `build.sh` |
| libhyprutils-dev 0.13.1 | snapshot.debian.org | SHA-1 pinned in `build.sh` |
| Hyprland 0.55.2 with fix #15416 | `tools/build-hyprland-zeta.sh` (compiled once) | `+zeta3` version checked during the build |
| hyprland-plugins (title bars, hyprbars), tag `v0.55.0` | GitHub, cloned by hook 0400 at build time | the clone must be the pinned commit of the tag, the ZETA patches must apply (`git apply --check`) and the plugin must compile, or the build stops |
| Flathub remote (`flathub.flatpakrepo`, with its signing key) | dl.flathub.org, added by hook 0700 | HTTPS; apps are installed later only after a click, and Flatpak checks Flathub's signature |

The Firefox start page is generated from the website
(`tools/gen-firefox-start-page.py`, after `tools/site-free-font.py` replaces
the website's font with the free Syne font). See [start-page.md](start-page.md).

## Automatic checks during the build

The build stops by itself if:

- a UI string has no Italian translation (`tools/i18n.py check`); the `.mo`
  catalogs are then compiled fresh from `po/*.po`;
- the Firefox start page or its policy is missing;
- the title bars (hyprbars) did not compile, or Hyprland is not the patched
  version;
- the boot archive (initramfs) is larger than 80 MB;
- some package is left to upgrade;
- the installer logo, Secure Boot support, the AI runtime or the AI model is
  missing (in a lite image: a chat model is there);
- `VERSION` is missing, or the version was not written into the image;
- LocalSend or Flathub is missing;
- a language offered in Settings > Language & Region did not compile.

If Python crashes while configuring packages (this happens at random under
amd64 emulation), `build.sh` resumes the configuration by itself, up to three
times.

## After the build

```bash
cd out && shasum -a 256 zetarays-$(cat ../VERSION)-*.iso zetarays-$(cat ../VERSION)-*.ova
```

## Upgrade file and update packages

```bash
tools/make-upgrade.sh          # out/zetarays-VERSION-upgrade-{arm64,amd64}.run (4.5, 5.0 and 5.1 systems, in place)
python3 tools/make-zeta-debs.py --desktop-dep && python3 tools/make-apt-repo.py   # out/debs-VERSION, out/apt (Software Update)
```

Both are explained in [UPDATES.md](UPDATES.md), with the steps to test them
and to publish the repository. `build.sh` puts the `zeta-rays-release`
package (the source of the ZETA RAYS updates) into the image when the
repository key exists (`tools/apt/gen-repo-key.py`).
