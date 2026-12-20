#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds the in-place upgrade file zetarays-TO-upgrade-ARCH.run.

Called by tools/make-upgrade.sh (read it first); standard library only, runs
on the Mac or on Linux. Everything that differs between the released FROM
configuration (.cache/src-FROM-release-config, read-only) and the current
tree is computed here, at bundle time: files, new packages, services,
reviewed build hooks.

    make_bundle.py --arch arm64 --to X.Y --out out/zetarays-X.Y-upgrade-arm64.run
                   [--ollama cache/ollama-linux-arm64.tar.zst] [--release-deb DEB]
                   [--colibri cache/colibri/colibri-VER-arm64.tar.zst]
                   [--also-from 5.1=DIR ...] [--known-etc tools/apt/known-etc.json]
                   [--accept-hooks]

FROM is the release the files are compared with (new packages, services,
user migration). --also-from names later releases the same file upgrades
too (6.0: 5.0 and 5.1; by default RELEASED_CONFIGS between FROM and TO):
their files count as the system's own, their own removed files are
removed, and the upgrade accepts their computers.
"""
import argparse
import ast
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zeta_files as zf  # noqa: E402
from zeta_upgrade import under_protected, version_key  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
CONFIG = os.path.join(ROOT, "live-build", "config")
INCLUDES = os.path.join(CONFIG, "includes.chroot")
REVIEWED = os.path.join(HERE, "hooks-reviewed.json")
I18N_IT = os.path.join(HERE, "data", "it.json")
# The released live-build/config of the releases after 4.5, read-only copies
# kept on the build computer (never in the public repository): a computer of
# each is judged by them, by the upgrade file (--also-from) and by the
# Software Update package (tools/make-zeta-debs.py).
RELEASED_CONFIGS = {"5.0": ".cache/published-5.0-config",
                    "5.1": ".cache/v60/src-5.1/live-build/config"}
# Earlier builds of a release that reached some computers (the first 5.0,
# delivered but never published): their files count as the system's own.
EARLIER_BUILDS = (".cache/v50plus/src-5.0-delivered/live-build/config",)
# Data folders every computer gets recorded and checked around the upgrade.
# None by default: each computer lists its own in /etc/zeta/protected-paths
# (private paths never go into a public file). The upgrade never writes
# under the protected roots, nor in what disks and media servers depend on
# (zeta_upgrade.under_protected, the same check the upgrade itself makes).
PROTECTED_DATA = []

# The patched Hyprland that each release installed (hook 0350, «+zeta2», 5.0 «+zeta3»).
HYPRLAND_RELEASED = {"2.5": "0.55.2+ds-1~bpo13+1+zeta2", "3.0": "0.55.2+ds-1~bpo13+1+zeta2",
                     "3.5": "0.55.2+ds-1~bpo13+1+zeta2", "4.0": "0.55.2+ds-1~bpo13+1+zeta2",
                     "4.5": "0.55.2+ds-1~bpo13+1+zeta2", "5.0": "0.55.2+ds-1~bpo13+1+zeta3",
                     "5.1": "0.55.2+ds-1~bpo13+1+zeta3"}
# GPU libraries the Ollama hook removes (0300): never bundled
OLLAMA_GPU = re.compile(r"^lib/ollama/(cuda_|rocm|.*jetpack)")


def die(msg):
    print("make_bundle: ERROR: " + msg, file=sys.stderr)
    sys.exit(1)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def released_configs(newer_than, older_than):
    """[(version, config)] of RELEASED_CONFIGS between the two releases
    (both excluded), oldest first. A missing copy stops the build: without
    it the computers of that release would be judged wrongly."""
    out = []
    for version in sorted(RELEASED_CONFIGS, key=version_key):
        if version_key(newer_than) < version_key(version) < version_key(older_than):
            config = os.path.join(ROOT, RELEASED_CONFIGS[version])
            if not os.path.isdir(os.path.join(config, "includes.chroot")):
                die("the released %s configuration is missing: %s" % (version, config))
            out.append((version, config))
    return out


def earlier_builds():
    """EARLIER_BUILDS present on this computer (absolute paths)."""
    return [c for c in (os.path.join(ROOT, d) for d in EARLIER_BUILDS)
            if os.path.isdir(os.path.join(c, "includes.chroot"))]


def write_files_tar(path, entries):
    """files.tar.gz: {path: entry} (zeta_files.collect, with data) as the
    image has them, owned by root."""
    with tarfile.open(path, "w:gz", format=tarfile.PAX_FORMAT, compresslevel=9) as tar:
        for name in sorted(entries):
            e = entries[name]
            ti = tarfile.TarInfo(name.lstrip("/"))
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            ti.mtime = int(time.time())
            if e["type"] == "link":
                ti.type = tarfile.SYMTYPE
                ti.linkname = e["target"]
                tar.addfile(ti)
            else:
                ti.mode = e["mode"]
                ti.size = len(e["data"])
                tar.addfile(ti, io.BytesIO(e["data"]))


def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------ hooks

def check_hooks(accept):
    hooks_dir = os.path.join(CONFIG, "hooks", "normal")
    data = json.load(open(REVIEWED, encoding="utf-8"))
    reviewed = data["hooks"]
    changed = []
    for fn in sorted(os.listdir(hooks_dir)):
        cur = file_sha(os.path.join(hooks_dir, fn))
        entry = reviewed.get(fn)
        if entry is None or entry.get("sha256") != cur:
            changed.append(fn)
            if accept:
                if entry is None:
                    entry = reviewed[fn] = {"upgrade": "skip", "how": "added by --accept-hooks: review"}
                entry["sha256"] = cur
    for fn in list(reviewed):
        if not os.path.exists(os.path.join(hooks_dir, fn)):
            changed.append(fn + " (removed)")
            if accept:
                del reviewed[fn]
    if changed and not accept:
        die("build hooks changed since they were reviewed for the upgrade: %s\n"
            "  Read each change and decide whether the upgrade must repeat it\n"
            "  (tools/upgrade/hooks-reviewed.json, zeta_upgrade.py), then run\n"
            "  tools/make-upgrade.sh --accept-hooks" % ", ".join(changed))
    if changed:
        with open(REVIEWED, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        print("hooks accepted: " + ", ".join(changed))
    return reviewed


# ------------------------------------------------------------ title bars

HYPRBARS_SO = "/usr/lib/zeta/hypr/hyprbars.so"
ELF_MACHINE = {"amd64": 62, "arm64": 183}


def same_hook(old_config, name):
    a = os.path.join(old_config, "hooks", "normal", name)
    return os.path.exists(a) and file_sha(a) == file_sha(os.path.join(CONFIG, "hooks", "normal", name))


def hyprbars_prebuilt(a, old_config):
    """The title bars plugin of the new image as a ready file, whenever
    hook 0400 changed since FROM.

    Hook 0400 compiles hyprbars in the image against the image's patched
    Hyprland (hook 0350). That plugin loads on every computer the upgrade
    leaves with that Hyprland: the ones whose Hyprland it replaces (the
    bundled packages, 4.5) and the ones that already have it (5.0 and 5.1:
    nothing rebuilds their plugin, so without this file they would keep
    the old title bars). It travels like any ZETA RAYS file: backed up,
    rolled back, checked, nothing compiled for it. None when hook 0400 is
    the one FROM ran."""
    if same_hook(old_config, "0400-zeta-hyprbars.hook.chroot"):
        return None
    if not a.hyprbars_so:
        die("hook 0400 changed: pass --hyprbars-so with the plugin of the new %s image "
            "(out/hyprbars-%s.so, written by build.sh)" % (a.arch, a.arch))
    entry = built_entry(a.hyprbars_so, a.arch, 0o644, "library")
    print("Title bars: built plugin bundled (%d KB)" % (entry["size"] // 1024))
    return entry


def built_entry(path, arch, mode, what):
    """A program or library built in the new image (out/, by build.sh) as a
    ZETA RAYS file of the bundle, after checking it is one for ARCH."""
    data = open(path, "rb").read()
    if data[:4] != b"\x7fELF" or int.from_bytes(data[18:20], "little") != ELF_MACHINE[arch]:
        die("%s is not a %s %s" % (path, arch, what))
    return {"type": "file", "policy": "zeta", "mode": mode, "size": len(data),
            "sha256": sha(data), "data": data}


POINTER_BIN = "/usr/libexec/zeta-pointer"
POINTER_HOOK = "0410-zeta-pointer.hook.chroot"


def pointer_prebuilt(a, old_config):
    """ZETA's pointer helper (6.0, hook 0410) as a ready file: hook 0410
    compiles it in the image and the computer being upgraded gets that same
    program (it needs only libraries every ZETA RAYS system has). Every
    pointer action of ZETA's computer use goes through it (6.0 has no other
    pointer tool), so a bundle for computers that never ran the hook cannot
    be made without it. None when FROM already ran the same hook."""
    if not os.path.exists(os.path.join(CONFIG, "hooks", "normal", POINTER_HOOK)) or \
            same_hook(old_config, POINTER_HOOK):
        return None
    if not a.pointer_bin:
        die("hook 0410 builds ZETA's pointer helper: pass --pointer-bin with the program of the "
            "new %s image (out/zeta-pointer-%s, written by build.sh)" % (a.arch, a.arch))
    entry = built_entry(a.pointer_bin, a.arch, 0o755, "program")
    print("Pointer helper: built program bundled (%d KB)" % (entry["size"] // 1024))
    return entry


# ------------------------------------------------------------ files

def generated(config, version):
    """Files the build writes outside includes.chroot that the upgrade owns:
    the Ollama service (hook 0300) and the extra package sources."""
    out = {}
    unit = zf.heredoc(os.path.join(config, "hooks", "normal", "0300-zeta-ollama.hook.chroot"),
                      "/etc/systemd/system/ollama.service")
    if unit:
        out["/etc/systemd/system/ollama.service"] = unit.encode()
    arch_dir = os.path.join(config, "archives")
    if os.path.isdir(arch_dir):
        for fn in sorted(os.listdir(arch_dir)):
            p = os.path.join(arch_dir, fn)
            if fn.endswith(".list.chroot"):
                out["/etc/apt/sources.list.d/" + fn[:-len(".chroot")]] = open(p, "rb").read()
            elif fn.endswith(".pref.chroot"):
                out["/etc/apt/preferences.d/" + fn[:-len(".pref.chroot")]] = open(p, "rb").read()
    entries = {}
    for path, data in out.items():
        entries[path] = {"policy": "conffile", "type": "file", "mode": 0o644, "size": len(data),
                         "sha256": sha(data), "data": data}
    return entries


def all_files(config, version):
    files = zf.collect(os.path.join(config, "includes.chroot"), version)
    files.update(generated(config, version))
    return files


# ------------------------------------------------------------ Kitten voices

KITTEN_DEST = "/usr/share/zeta/voices/kitten/"
KITTEN_SCRIPT = os.path.join(ROOT, "tools", "download-kitten.sh")


def kitten_sums(script=KITTEN_SCRIPT):
    """{file name: sha256} pinned by tools/download-kitten.sh."""
    text = open(script, encoding="utf-8").read()
    return dict(re.findall(r"^fetch\s+(\S+)\s+([0-9a-f]{64})\s*$", text, re.M))


def kitten_files(src):
    """The Kitten TTS 2 Mini files hook 0210 copies into the image (model,
    vocabulary, voice packs), as bundle entries under KITTEN_DEST. They are
    not in includes.chroot (build.sh puts them in the excluded piper-cache):
    without them an upgraded computer simply does not list the Kitten
    voices (speech.installed_voices checks the model). Each file must match
    the checksum pinned in download-kitten.sh. The voice in use is never
    changed: the new voices are only offered in Settings > AI > Voice."""
    sums = kitten_sums()
    out = {}
    for fn in sorted(os.listdir(src)):
        if not (fn in ("kitten_tts_2_mini.onnx", "vocab.json") or re.match(r"voices_[a-z]+\.npz$", fn)):
            continue
        data = open(os.path.join(src, fn), "rb").read()
        if sums.get(fn) != sha(data):
            die("%s does not match the checksum in tools/download-kitten.sh" % os.path.join(src, fn))
        out[KITTEN_DEST + fn] = {"type": "file", "policy": "zeta", "mode": 0o644, "size": len(data),
                                 "sha256": sha(data), "data": data}
    if KITTEN_DEST + "kitten_tts_2_mini.onnx" not in out:
        die("the Kitten model is missing from %s (tools/download-kitten.sh)" % src)
    return out


def optional_models(includes):
    """AI models Settings offers but never installs by itself (the vision
    model, 5.0): named in the summary at the end of the upgrade."""
    try:
        text = open(os.path.join(includes, "usr/lib/zeta/intelligence/vision.py"), encoding="utf-8").read()
    except OSError:
        return []
    m = re.search(r'^VISION_MODEL\s*=\s*"([^"]+)"', text, re.M)
    return [m.group(1)] if m else []


def firewall_note(files_manifest, includes):
    """True when the firewall file of this release carries the sets of the
    phone link and the hotspot (5.0). The upgrade shows the note only on a
    computer that keeps its own changed copy of an older file (conflict)."""
    if "/etc/nftables.conf" not in files_manifest:
        return False
    try:
        text = open(os.path.join(includes, "etc/nftables.conf"), encoding="utf-8").read()
    except OSError:
        return False
    return "set phone_lan" in text and "set hotspot_ifaces" in text


# ------------------------------------------------------------ the plan

# Image-only defaults the upgrade must not repeat on an installed system:
# the unattended-upgrades power-off guard is off in the image and turned
# on by zeta-auto-updates together with automatic updates (installer,
# Settings), so an installed system already has the state its owner chose.
IMAGE_ONLY_UNITS = {("disable", "unattended-upgrades.service")}


def compute(config, old_config, arch, to, from_, extra=None, also_old=(), also_from=(), known_etc=None):
    """What the bundle carries, from the configurations: the file manifest
    (with the data of each file), the files no longer shipped, the package
    names of both releases, the services to switch, the releases whose
    computers it upgrades and what each of them shipped ("shas"). Pure apart from reading the trees; used by main()
    and the tests, so a test and a real bundle can never disagree.

    also_from: [(version, config)] of later releases the bundle upgrades too
    (6.0: 5.0 and 5.1). For each file the manifest records what every
    release shipped ("shipped": {version: sha256} for /etc files, which the
    upgrade treats like dpkg conffiles; "shipped": [versions] for removed
    files), so a computer is judged by its own release: an /etc file its
    release shipped and the owner deleted stays deleted, one this release
    did not change against it stays as the owner has it, and a file only a
    later release shipped is removed only from computers that have it.
    known_etc: {path: [sha256]} of /etc files as installed images had them
    (tools/apt/known-etc.json): also the system's own."""
    new = all_files(config, to)
    old = all_files(old_config, from_)
    new.update(extra or {})
    files_manifest, removed = {}, {}
    for path, e in new.items():
        m = {k: e[k] for k in ("type", "policy", "mode", "sha256", "size")}
        if e["type"] == "link":
            m["target"] = e["target"]
        if path in old:
            m["shipped_before"] = True
            m["old"] = [old[path]["sha256"]]
        files_manifest[path] = m
    for path, e in old.items():
        if path not in new:
            removed[path] = {"policy": e["policy"], "old": [e["sha256"]]}

    def known(target, digest):
        if digest not in target.setdefault("old", []):
            target["old"].append(digest)

    accepts = [from_]
    # {release: {path: sha256}} of what each release shipped: what changed
    # since a computer's own release (tools/make-zeta-debs.py, caches)
    shas = {from_: {p: e["sha256"] for p, e in old.items()}}
    if also_from:
        for m in files_manifest.values():
            if m["policy"] == "conffile":
                m["shipped"] = {}
        for path, e in old.items():
            if path in removed:
                removed[path]["shipped"] = [from_]
            elif e["policy"] == "conffile":
                files_manifest[path]["shipped"][from_] = e["sha256"]
        for version, other in also_from:
            accepts.append(version)
            later = all_files(other, version)
            shas[version] = {p: e["sha256"] for p, e in later.items()}
            for path, e in later.items():
                if path in files_manifest:
                    known(files_manifest[path], e["sha256"])
                    if e["policy"] == "conffile":
                        files_manifest[path].setdefault("shipped", {})[version] = e["sha256"]
                else:
                    target = removed.setdefault(path, {"policy": e["policy"], "old": []})
                    known(target, e["sha256"])
                    target.setdefault("shipped", []).append(version)
    # earlier builds of the same release that reached some computers (the
    # first 5.0, delivered but never published): their files are the
    # system's own too, never a change of the owner's. They only add known
    # contents: "shipped_before" stays a fact of FROM, otherwise a file new
    # since FROM, missing on a FROM computer, would be taken for one its
    # owner deleted and never installed (udev rules, unit links: 11 Dec)
    for extra_config in also_old:
        for path, e in all_files(extra_config, to).items():
            target = files_manifest.get(path) or removed.get(path)
            if target is not None and e.get("sha256"):
                known(target, e["sha256"])
    for path, digests in (known_etc or {}).items():
        target = files_manifest.get(path) or removed.get(path)
        if target is not None and target["policy"] == "conffile":
            for digest in digests:
                known(target, digest)
    new_pk = zf.packages(os.path.join(config, "package-lists"), arch)
    old_pk = zf.packages(os.path.join(old_config, "package-lists"), arch)
    # per release, the packages its lists had and this release's do not:
    # the upgrade removes them from that release's computers when nothing
    # else needs them (6.0: switcheroo-control, a daemon nothing used)
    retired = {from_: sorted(old_pk - new_pk)}
    for version, other in also_from:
        retired[version] = sorted(zf.packages(os.path.join(other, "package-lists"), arch) - new_pk)
    units_new = zf.hook_units(os.path.join(config, "hooks", "normal"))
    units_old = zf.hook_units(os.path.join(old_config, "hooks", "normal"))
    units = {}
    for verb, unit in sorted(units_new - units_old - IMAGE_ONLY_UNITS):
        units.setdefault(verb, []).append(unit)
    return {"new": new, "old": old, "files": files_manifest, "remove": removed,
            "packages": {"new": sorted(new_pk - old_pk), "retired": retired},
            "units": units, "accepts": accepts, "shas": shas}


# ------------------------------------------------------------ Ollama

def slim_ollama(src, dest):
    """The Ollama runtime without the GPU libraries, as .tar.xz (the hook
    removes them from the image too). Returns (sha256 of bin/ollama, size)."""
    if src.endswith(".zst"):
        if not shutil.which("zstd"):
            die("zstd is needed to read %s" % src)
        proc = subprocess.Popen(["zstd", "-dc", src], stdout=subprocess.PIPE)
        stream = proc.stdout
    else:
        proc, stream = None, open(src, "rb")
    bin_sha, size = None, 0
    with tarfile.open(fileobj=stream, mode="r|*") as tin, \
            tarfile.open(dest, "w:xz", format=tarfile.PAX_FORMAT, preset=6) as tout:
        for m in tin:
            name = m.name.lstrip("./")
            if not (name.startswith(("bin/", "lib/ollama/")) or name in ("bin", "lib", "lib/ollama")):
                continue
            if OLLAMA_GPU.match(name):
                continue
            m.name = name
            m.uid = m.gid = 0
            m.uname = m.gname = "root"
            if m.isfile():
                data = tin.extractfile(m).read()
                if name == "bin/ollama":
                    bin_sha = sha(data)
                size += len(data)
                tout.addfile(m, io.BytesIO(data))
            elif m.isdir() or m.issym():
                tout.addfile(m)
    if proc:
        if proc.wait() != 0:
            die("could not decompress %s" % src)
    if not bin_sha:
        die("bin/ollama is missing from %s" % src)
    return bin_sha, size


# ------------------------------------------------------------ texts

def strings_used():
    """English texts of zeta_upgrade.py (_("...")) and stub.sh (t "...")."""
    found = set()
    tree = ast.parse(open(os.path.join(HERE, "zeta_upgrade.py"), encoding="utf-8").read())
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_"
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            found.add(node.args[0].value)
    stub = open(os.path.join(HERE, "stub.sh"), encoding="utf-8").read()
    stub_found = set(re.findall(r'\bt "((?:[^"\\$`]|\\.)*)"', stub))
    return found, stub_found


def translations():
    py, stub = strings_used()
    table = {}
    for item in json.load(open(I18N_IT, encoding="utf-8")):
        table[item["en"]] = item["it"]
    missing = sorted((py | stub) - set(table))
    if missing:
        die("upgrade texts without an Italian translation in %s:\n  %s" % (I18N_IT, "\n  ".join(missing)))
    unused = sorted(set(table) - py - stub)
    if unused:
        print("note: translations no longer used: %s" % "; ".join(unused))
    return {k: table[k] for k in py}, {k: table[k] for k in stub}


def bash_quote(s):
    return "$'" + s.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n") + "'"


# ------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", required=True, choices=("amd64", "arm64"))
    ap.add_argument("--to", required=True)
    ap.add_argument("--from", dest="from_", default="4.5")
    ap.add_argument("--old-config", default="")
    ap.add_argument("--also-old-config", action="append", default=[],
                    help="an earlier build of the new release whose files count as the system's own")
    ap.add_argument("--also-from", action="append", default=[], metavar="VERSION=CONFIG",
                    help="a later release this file upgrades too, with its released live-build/config")
    ap.add_argument("--known-etc", default="",
                    help="tools/apt/known-etc.json: /etc files as installed images had them")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ollama", default="")
    ap.add_argument("--localsend", default="",
                    help="the LocalSend .deb of the image, installed by replaying hook 0360")
    ap.add_argument("--colibri", default="",
                    help="the Colibri runtime (tools/build-colibri.sh), installed by replaying hook 0310")
    ap.add_argument("--hypr-cache", default=os.path.join(ROOT, "cache", "hyprland-zeta"))
    ap.add_argument("--release-deb", default="")
    ap.add_argument("--hyprbars-so", default="",
                    help="hyprbars.so of the new image (out/hyprbars-ARCH.so, written by build.sh)")
    ap.add_argument("--pointer-bin", default="",
                    help="zeta-pointer of the new image (out/zeta-pointer-ARCH, written by build.sh)")
    ap.add_argument("--kitten", default="",
                    help="cache/kitten (tools/download-kitten.sh): the Kitten voices, offered in Settings")
    ap.add_argument("--accept-hooks", action="store_true")
    a = ap.parse_args()
    old_config = a.old_config or os.path.join(ROOT, ".cache", "src-%s-release-config" % a.from_)
    if not os.path.isdir(os.path.join(old_config, "includes.chroot")):
        die("the released %s configuration is missing: %s" % (a.from_, old_config))
    if a.to == a.from_:
        die("VERSION is still %s: nothing to upgrade to" % a.to)
    also_from = []
    for item in a.also_from:
        version, _sep, other = item.partition("=")
        if not re.fullmatch(r"[0-9]+\.[0-9]+", version) or version in (a.from_, a.to) or \
                not os.path.isdir(os.path.join(other, "includes.chroot")):
            die("--also-from %s: want VERSION=DIR, DIR the released live-build/config of VERSION" % item)
        also_from.append((version, other))
    if not a.also_from:
        also_from = released_configs(a.from_, a.to)
    also_old = [c for c in a.also_old_config if os.path.isdir(os.path.join(c, "includes.chroot"))] \
        if a.also_old_config else earlier_builds()
    known_etc = json.load(open(a.known_etc, encoding="utf-8")) if a.known_etc else None

    reviewed = check_hooks(a.accept_hooks)

    extra = {}
    prebuilt_bars = hyprbars_prebuilt(a, old_config)
    if prebuilt_bars:
        extra[HYPRBARS_SO] = prebuilt_bars
    pointer = pointer_prebuilt(a, old_config)
    if pointer:
        extra[POINTER_BIN] = pointer
    if a.kitten:
        extra.update(kitten_files(a.kitten))
        print("Kitten voices: %s (offered in Settings, the voice in use stays)" % a.kitten)
    else:
        print("note: no --kitten: the upgraded computers will not list the Kitten voices")
    plan = compute(CONFIG, old_config, a.arch, a.to, a.from_, extra,
                   also_old,
                   also_from, known_etc)
    new, files_manifest, removed, units = plan["new"], plan["files"], plan["remove"], plan["units"]
    if "/etc/systemd/system/ollama.service" not in new:
        die("the ollama.service text was not found in hook 0300 (cat > ... <<'UNIT')")

    work = tempfile.mkdtemp(prefix="zeta-bundle-")
    try:
        pay = os.path.join(work, "payload")
        os.makedirs(os.path.join(pay, "hooks"))
        # files.tar.gz: every file of the release, as the image has it
        write_files_tar(os.path.join(pay, "files.tar.gz"), new)

        ollama = None
        unpacked = 0
        if a.ollama:
            print("Ollama runtime: %s (GPU libraries left out)" % a.ollama)
            bin_sha, unpacked = slim_ollama(a.ollama, os.path.join(pay, "ollama-runtime.tar.xz"))
            ollama = {"archive": "ollama-runtime.tar.xz", "binary_sha256": bin_sha, "size": unpacked}

        # Hyprland: only when the patched build is not the one FROM installed
        if a.from_ not in HYPRLAND_RELEASED:
            die("unknown Hyprland of release %s: add it to HYPRLAND_RELEASED" % a.from_)
        HYPRLAND_FROM = HYPRLAND_RELEASED[a.from_]
        hypr = None
        hooks_dir = os.path.join(CONFIG, "hooks", "normal")
        hdir = os.path.join(a.hypr_cache, a.arch)
        debs = sorted(os.listdir(hdir)) if os.path.isdir(hdir) else []
        hdeb = [d for d in debs if re.match(r"hyprland_.*_%s\.deb$" % a.arch, d)]
        hver = hdeb[0].split("_")[1] if hdeb else HYPRLAND_FROM
        # a changed hook 0400 alone needs no packages: the plugin travels built
        if hver != HYPRLAND_FROM or not same_hook(old_config, "0350-zeta-hyprland-patched.hook.chroot"):
            want = [d for d in debs if re.match(
                r"(hyprland|hyprland-dev|libaquamarine10|libaquamarine-dev|libhyprutils-dev)_.*_%s\.deb$" % a.arch, d)]
            if len(want) < 5:
                die("Hyprland changed (%s) but its packages are missing from %s" % (hver, hdir))
            os.makedirs(os.path.join(pay, "hyprland"))
            for d in want:
                shutil.copy2(os.path.join(hdir, d), os.path.join(pay, "hyprland", d))
            for h in ("0350-zeta-hyprland-patched.hook.chroot", "0400-zeta-hyprbars.hook.chroot"):
                shutil.copy2(os.path.join(hooks_dir, h), os.path.join(pay, "hooks", h))
            hypr = {"version": hver, "debs": want}
            print("Hyprland: %s -> %s (packages bundled, title bars rebuilt on the computer)" % (HYPRLAND_FROM, hver))
        else:
            print("Hyprland: unchanged (%s)" % hver)

        colibri = None
        if a.colibri:
            # next to hooks/: hook 0310 looks for it there (replayed below)
            shutil.copy2(a.colibri, os.path.join(pay, "colibri-runtime.tar.zst"))
            colibri = {"archive": "colibri-runtime.tar.zst", "size": os.path.getsize(a.colibri)}
            print("Colibri runtime: %s" % a.colibri)
        localsend = None
        if a.localsend:
            # in localsend/ next to hooks/: hook 0360 looks for it there; it
            # installs it only when the computer has another version
            os.makedirs(os.path.join(pay, "localsend"))
            shutil.copy2(a.localsend, os.path.join(pay, "localsend", os.path.basename(a.localsend)))
            localsend = {"deb": os.path.basename(a.localsend), "size": os.path.getsize(a.localsend)}
            print("LocalSend: %s" % a.localsend)
        replay = sorted(h for h, e in reviewed.items() if e.get("upgrade") == "replay"
                        and os.path.exists(os.path.join(hooks_dir, h))
                        and (colibri or h != "0310-zeta-colibri.hook.chroot")
                        and (localsend or h != "0360-zeta-localsend.hook.chroot"))
        for h in replay:
            shutil.copy2(os.path.join(hooks_dir, h), os.path.join(pay, "hooks", h))

        release_deb = None
        if a.release_deb:
            release_deb = os.path.basename(a.release_deb)
            shutil.copy2(a.release_deb, os.path.join(pay, release_deb))

        models = []
        dl = open(os.path.join(ROOT, "tools", "download-ai-model.sh"), encoding="utf-8").read()
        mm = re.search(r'^MODELS="([^"]*)"', dl, re.M)
        if mm:
            models = mm.group(1).split()

        it_py, it_stub = translations()
        files_size = sum(e["size"] for e in new.values())
        manifest = {
            "format": 1, "from": a.from_, "to": a.to, "arch": a.arch,
            # the releases whose computers this file upgrades (FROM first)
            "accepts": plan["accepts"],
            "bundle_id": "%s-%s-%s" % (a.to, a.arch, file_sha(os.path.join(pay, "files.tar.gz"))[:16]),
            "built": time.strftime("%Y-%m-%d %H:%M:%S"),
            "files": files_manifest, "remove": removed,
            "packages": plan["packages"],
            "units": units, "ollama": ollama, "hyprland": hypr, "replay": replay, "colibri": colibri,
            "localsend": localsend,
            "release_deb": release_deb, "models": models,
            # offered by Settings, never downloaded by the upgrade (5.0: vision)
            "optional_models": optional_models(INCLUDES),
            # the firewall file of this release adds rules a feature needs
            # (5.0: phone link, hotspot): a computer that keeps its own copy is told
            "firewall_note": firewall_note(files_manifest, INCLUDES),
            # the files and their backup twice, Ollama and its backup, room for apt
            "space_needed": 2 * files_size + 2 * unpacked + 1536 * 1024 * 1024 +
                            (8 * colibri["size"] if colibri else 0) +
                            (6 * localsend["size"] if localsend else 0),
            "i18n": {"it": it_py},
            # data folders recorded before the upgrade and checked after it
            # (zeta_upgrade.py, "protected data"); a computer adds its own in
            # /etc/zeta/protected-paths
            "protected_data": PROTECTED_DATA,
        }
        touching = sorted(p for p in list(files_manifest) + list(removed) if under_protected(p))
        if touching:
            die("the bundle would write under a protected folder: %s" % ", ".join(touching[:5]))
        shutil.copy2(os.path.join(HERE, "zeta_upgrade.py"), os.path.join(pay, "zeta_upgrade.py"))
        with open(os.path.join(pay, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=1, ensure_ascii=False, sort_keys=True)
        sums = []
        for base, _dirs, fns in os.walk(pay):
            for fn in sorted(fns):
                p = os.path.join(base, fn)
                sums.append("%s  %s\n" % (file_sha(p), os.path.relpath(p, pay)))
        with open(os.path.join(pay, "SHA256SUMS"), "w") as f:
            f.write("".join(sorted(sums, key=lambda l: l.split("  ", 1)[1])))

        payload = os.path.join(work, "payload.tar")
        with tarfile.open(payload, "w", format=tarfile.PAX_FORMAT) as tar:
            for fn in sorted(os.listdir(pay)):
                tar.add(os.path.join(pay, fn), arcname=fn, filter=_root_owned)
        size = os.path.getsize(payload)
        payload_sha = file_sha(payload)

        name = os.path.basename(a.out)
        stub = open(os.path.join(HERE, "stub.sh"), encoding="utf-8").read()
        i18n = "\n".join("            %s) printf '%%s' %s; return ;;" % (bash_quote(k), bash_quote(v))
                         for k, v in sorted(it_stub.items()))
        stub = (stub.replace("@TO@", a.to).replace("@FROM@", a.from_).replace("@ARCH@", a.arch)
                .replace("@NAME@", name).replace("@SIZE@", str(size)).replace("@SHA256@", payload_sha)
                .replace('            "@I18N@") ;;', i18n))
        # fixed width: the offset does not change the length of the script
        offset = len(stub.replace("@OFFSET@", " " * 12).encode("utf-8"))
        stub = stub.replace("@OFFSET@", str(offset).ljust(12))
        assert len(stub.encode("utf-8")) == offset, "stub length changed"
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        tmp = a.out + ".partial"
        with open(tmp, "wb") as out, open(payload, "rb") as src:
            out.write(stub.encode("utf-8"))
            shutil.copyfileobj(src, out)
        os.chmod(tmp, 0o755)
        os.replace(tmp, a.out)
        with open(a.out + ".sha256", "w") as f:
            f.write("%s  %s\n" % (file_sha(a.out), name))

        counts = {}
        for e in files_manifest.values():
            counts[e["policy"]] = counts.get(e["policy"], 0) + 1
        print("files: %d (%s); no longer shipped: %d" % (
            len(files_manifest), ", ".join("%s %d" % kv for kv in sorted(counts.items())), len(removed)))
        print("upgrades the computers of: %s" % ", ".join(manifest["accepts"]))
        for p in sorted(removed):
            print("  removed since %s: %s" % ("/".join(removed[p].get("shipped", [a.from_])), p))
        print("new packages (%s): %s" % (a.arch, " ".join(manifest["packages"]["new"]) or "none"))
        for version, names in sorted(manifest["packages"]["retired"].items()):
            if names:
                print("packages of %s no longer in the lists (removed when nothing needs them): %s"
                      % (version, " ".join(names)))
        print("services: %s" % (json.dumps(units) if units else "no new enable/disable"))
        print("replayed hooks: %s" % (", ".join(replay) or "none"))
        print("package source package: %s" % (release_deb or "NOT INCLUDED (no repository key)"))
        print("%s: %.1f MB" % (a.out, os.path.getsize(a.out) / 1048576.0))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _root_owned(ti):
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = "root"
    return ti


if __name__ == "__main__":
    main()
