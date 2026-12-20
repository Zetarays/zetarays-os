#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes the user migration of a release:
usr/share/zeta/migration/update-TO-0-defaults.json and the earlier release's
hyprland.lua it compares against ("-0-defaults" sorts it before the other
update-TO-*.json files, which patch only what a user changed).

    tools/upgrade/gen_migration.py 3.5 [--from 3.0] [--config DIR] [--also-config 5.0=DIR ...]

Input: the released configuration of FROM (.cache/src-FROM-release-config,
or DIR: the live-build/config folder of an untouched copy of FROM, read-only)
and the migration files already shipped. It only depends on
FROM, so it is generated once per release; zeta-migrate-user reads /etc/skel
of the running system for the new content.

--also-config names an earlier release whose users reach TO through this
file too (6.0: 5.0 users, whose 5.1 steps only patched a few lines): its
default files count as never changed, as they are and as the text steps of
the releases in between leave them.
"""
import argparse
import fnmatch
import glob
import hashlib
import json
import os
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INCLUDES = os.path.join(ROOT, "live-build", "config", "includes.chroot")
MIGRATION = os.path.join(INCLUDES, "usr", "share", "zeta", "migration")
# files Debian puts in /etc/skel (bash): never re-created
DEBIAN_SKEL = [".bashrc", ".profile", ".bash_logout"]
LUA_APPEND_EXCLUDE = ["zeta-snap "]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def version_key(v):
    return tuple(int(x) for x in v.split("."))


def text_steps_between(older, newer):
    """The "text" steps of the migration files of the releases after OLDER
    and before NEWER, in the order zeta-migrate-user runs them."""
    steps = []
    for fn in sorted(glob.glob(os.path.join(MIGRATION, "update-*.json"))):
        v = os.path.basename(fn)[len("update-"):].split("-")[0]
        try:
            if not version_key(older) < version_key(v) < version_key(newer):
                continue
        except ValueError:
            continue
        steps += [s for s in json.load(open(fn, encoding="utf-8"))["steps"] if s["kind"] == "text"]
    return steps


def as_patched(rel, text, steps):
    """TEXT of the default file REL after STEPS (the same rules as
    zeta-migrate-user's step_text). Pure."""
    for s in steps:
        if not any(fnmatch.fnmatch("~/" + rel, w) for w in s["where"]):
            continue
        if s.get("scope") == "whole":
            if text.strip() == s["old"]:
                text = text.replace(s["old"], s["new"])
        elif s["old"] in text:
            text = text.replace(s["old"], s["new"])
    return text


def also_hashes(skel, steps):
    """{rel: [sha256]} of the default files of another release: as shipped
    and as the text steps in between leave them."""
    out = {}
    for base, dirs, files in os.walk(skel):
        for name in sorted(files):
            p = os.path.join(base, name)
            if name == ".DS_Store" or os.path.islink(p):
                continue
            rel = os.path.relpath(p, skel)
            data = open(p, "rb").read()
            found = [sha(data)]
            try:
                patched = as_patched(rel, data.decode("utf-8"), steps).encode("utf-8")
            except UnicodeDecodeError:
                patched = data
            if sha(patched) not in found:
                found.append(sha(patched))
            out[rel] = found
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("to")
    ap.add_argument("--from", dest="from_", default="3.5")
    ap.add_argument("--config", help="live-build/config of FROM (default .cache/src-FROM-release-config)")
    ap.add_argument("--also-config", action="append", default=[], metavar="VERSION=DIR",
                    help="live-build/config of an earlier release whose users this file also serves")
    a = ap.parse_args()
    config = a.config or os.path.join(ROOT, ".cache", "src-%s-release-config" % a.from_)
    skel = os.path.join(config, "includes.chroot", "etc", "skel")
    if not os.path.isdir(skel):
        ap.error("no etc/skel in %s" % config)
    known_hashes, known_paths = {}, list(DEBIAN_SKEL)
    for base, dirs, files in os.walk(skel):
        for name in sorted(files) + sorted(d for d in dirs if os.path.islink(os.path.join(base, d))):
            p = os.path.join(base, name)
            rel = os.path.relpath(p, skel)
            if name == ".DS_Store":
                continue
            known_paths.append(rel)
            if os.path.isfile(p) and not os.path.islink(p):
                known_hashes[rel] = [sha(open(p, "rb").read())]
    # versions shipped by earlier releases (an untouched old copy is replaced too)
    for fn in sorted(os.listdir(MIGRATION)):
        if not fn.endswith(".json") or fn == "update-%s-0-defaults.json" % a.to:
            continue
        for step in json.load(open(os.path.join(MIGRATION, fn), encoding="utf-8"))["steps"]:
            if step["kind"] != "skel":
                continue
            for rel, hashes in step["files"].items():
                rel = step.get("renamed", {}).get(rel, rel)
                if rel in known_hashes:
                    known_hashes[rel] += [h for h in hashes if h not in known_hashes[rel]]
    for item in a.also_config:
        version, _sep, other = item.partition("=")
        other_skel = os.path.join(other, "includes.chroot", "etc", "skel")
        if not os.path.isdir(other_skel):
            ap.error("--also-config %s: no etc/skel in %s" % (item, other))
        for rel, hashes in also_hashes(other_skel, text_steps_between(version, a.to)).items():
            if rel in known_hashes:
                known_hashes[rel] += [h for h in hashes if h not in known_hashes[rel]]
    base_dir = os.path.join(MIGRATION, "base-%s" % a.from_)
    os.makedirs(base_dir, exist_ok=True)
    shutil.copyfile(os.path.join(skel, ".config", "hypr", "hyprland.lua"), os.path.join(base_dir, "hyprland.lua"))
    data = {
        "description": "ZETA RAYS %s to %s: default settings files the user never changed are "
                       "replaced with the new ones; changed ones stay (new version kept for comparison); "
                       "new shortcuts are added to a changed hyprland.lua; new files are added." % (a.from_, a.to),
        "steps": [
            {"kind": "skel", "keep_new": True, "files": dict(sorted(known_hashes.items()))},
            {"kind": "lua-append", "file": ".config/hypr/hyprland.lua",
             "base": "/usr/share/zeta/migration/base-%s/hyprland.lua" % a.from_,
             "marker": "ZETA RAYS %s" % a.to,
             # shortcuts whose command needs functions of the new hyprland.lua
             # (zeta-snap -> zeta_snap() via hyprctl eval): not added to an old file
             "exclude": LUA_APPEND_EXCLUDE},
            {"kind": "skel-new", "known": sorted(set(known_paths))},
        ],
    }
    out = os.path.join(MIGRATION, "update-%s-0-defaults.json" % a.to)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    print("written", out, "and", os.path.join(base_dir, "hyprland.lua"))


if __name__ == "__main__":
    main()
