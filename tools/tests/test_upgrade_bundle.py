#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Completeness of the in-place upgrade bundle (tools/upgrade/make_bundle.py):
what the bundle carries is compared with the tree, so a new file, unit,
package, build hook or settings change cannot be forgotten by the .run.

  - every file of live-build/config/includes.chroot is in the bundle or left
    out by a rule of zeta_files.EXCLUDE_* (never ZETA code, units or
    settings);
  - every build hook was reviewed for the upgrade at its current content
    (tools/upgrade/hooks-reviewed.json);
  - every systemd unit the bundle carries is started by something (an enable
    link in the bundle, a systemctl line of a hook, a timer, udev or a ZETA
    program naming it), and every enable link points to a unit it carries;
  - every upgrade text has its Italian translation;
  - against the released configuration of the previous version
    (.cache/src-FROM-release-config, kept on the build computer, not in the
    public repository; these checks are skipped without it): files no longer
    shipped are removed, new packages have their one-line comment, every
    default settings file (/etc/skel) that changed has its user migration,
    and nothing is written under a protected folder or the person's own
    settings.

    python3 tools/tests/test_upgrade_bundle.py
"""
import glob
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools", "upgrade"))
import make_bundle as MB  # noqa: E402
import zeta_files as ZF  # noqa: E402
import zeta_upgrade as U  # noqa: E402

CONFIG = os.path.join(ROOT, "live-build", "config")
INCLUDES = os.path.join(CONFIG, "includes.chroot")
MIGRATION = os.path.join(INCLUDES, "usr", "share", "zeta", "migration")
UNIT_RX = re.compile(r"^/(usr/lib/systemd|etc/systemd|etc/skel/\.config/systemd)/(system|user)/"
                     r"([^/]+\.(service|timer|path|socket|target|mount))$")
# Rules of zeta_files that may leave files out, each with its reason. A new
# rule must be added here too: the test fails on a rule it does not know.
KNOWN_EXCLUDES = {
    "usr/share/ollama/": "AI models: Settings > AI offers the download",
    "usr/share/zeta/ollama-runtime.tar.zst": "build input, the bundle carries its own runtime",
    "usr/share/zeta/colibri-runtime.tar.zst": "build input (make_bundle --colibri)",
    "usr/share/zeta/piper-cache/": "build input of hook 0210 (Kitten: make_bundle --kitten)",
    "usr/share/zeta/vosk-cache/": "build input of hook 0200 (speech models are not upgraded)",
    "usr/share/zeta/hyprland-patched/": "build input of hook 0350",
    "usr/share/zeta/localsend/": "build input (make_bundle --localsend)",
    "usr/share/zeta/apt-release/": "build input of hook 9993 (make_bundle --release-deb)",
    "usr/share/zeta/pointer-src/": "build input of hook 0410 (make_bundle --pointer-bin)",
    "usr/share/zeta/version": "written by the build and by write_version()",
    "usr/share/zeta/edition": "written by the build; each computer keeps its own edition",
    "etc/live/": "live session only",
    "usr/lib/live/": "live session only",
    "etc/calamares/": "the installer removes itself",
    "usr/share/calamares/": "the installer removes itself",
}

passed = failed = skipped = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail if detail != "" else "")


def baseline():
    """(version, folder) of the newest released configuration older than
    the tree, or (None, None)."""
    found = []
    for d in glob.glob(os.path.join(ROOT, ".cache", "src-*-release-config")):
        v = os.path.basename(d)[len("src-"):-len("-release-config")]
        if re.match(r"^\d+\.\d+$", v) and os.path.isdir(os.path.join(d, "includes.chroot")):
            found.append((tuple(int(x) for x in v.split(".")), v, d))
    if not found:
        return None, None
    _k, v, d = max(found)
    return v, d


def tree_paths():
    """Every file and link of includes.chroot, walked here independently of
    zeta_files.collect (relative paths)."""
    out = set()
    for base, dirs, files in os.walk(INCLUDES):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(base, d))]:
            out.add(os.path.relpath(os.path.join(base, name), INCLUDES).replace(os.sep, "/"))
    return out


# ------------------------------------------------------------ 1. files

new = MB.all_files(CONFIG, "test")
bundled = {p.lstrip("/") for p in new}
check("exclusion rules known", set(ZF.EXCLUDE_PREFIXES) <= set(KNOWN_EXCLUDES),
      sorted(set(ZF.EXCLUDE_PREFIXES) - set(KNOWN_EXCLUDES)))
missing = []
for rel in sorted(tree_paths()):
    if rel in bundled:
        continue
    full = os.path.join(INCLUDES, rel)
    if not (os.path.islink(full) or os.path.isfile(full)):
        missing.append(rel + " (not a file or link)")
    elif not ZF.excluded(rel):
        missing.append(rel)
check("every tree file is in the bundle or excluded by a known rule", not missing, missing[:10])
# the rules never leave out ZETA code, units or settings
code = [rel for rel in tree_paths() if ZF.excluded(rel)
        and not any(p in rel.split("/") or rel.endswith(ZF.EXCLUDE_SUFFIXES) for p in ZF.EXCLUDE_NAMES)
        and not os.path.basename(rel).startswith("._")
        and (rel.startswith(("usr/lib/zeta/", "usr/local/bin/", "usr/libexec/", "etc/skel/", "etc/zeta/",
                             "usr/lib/systemd/", "etc/systemd/")) or rel.endswith(".py"))]
check("no ZETA code or unit is excluded", not code, code[:10])
check("generated files are carried", "/etc/systemd/system/ollama.service" in new)
check("bundle writes nothing under a protected folder", not [p for p in new if U.under_protected(p)],
      [p for p in new if U.under_protected(p)][:5])
check("the computer's own lists are never shipped",
      U.PROTECTED_LIST not in new and U.KEEP_LIST not in new)

# ------------------------------------------------------------ 2. build hooks

reviewed = json.load(open(MB.REVIEWED, encoding="utf-8"))["hooks"]
hooks_dir = os.path.join(CONFIG, "hooks", "normal")
for fn in sorted(os.listdir(hooks_dir)):
    e = reviewed.get(fn)
    check("hook reviewed: " + fn, e is not None and e.get("sha256") == MB.file_sha(os.path.join(hooks_dir, fn))
          and e.get("upgrade") in ("replay", "partial", "conditional", "skip") and e.get("how"),
          "changed since its review: read it, update tools/upgrade/hooks-reviewed.json (and zeta_upgrade.py)")
for fn in reviewed:
    check("reviewed hook exists: " + fn, os.path.exists(os.path.join(hooks_dir, fn)))

# ------------------------------------------------------------ 3. services

units = {}
for p in new:
    m = UNIT_RX.match(p)
    if m and new[p]["type"] == "file":
        units[m.group(3)] = p
links = {p: e["target"] for p, e in new.items() if e["type"] == "link"}
wanted = {os.path.basename(p) for p in links if re.search(r"/[^/]+\.(wants|requires)/[^/]+$", p)}
hook_enabled = {u for verb, u in ZF.hook_units(hooks_dir) if verb in ("enable", "global-enable")}
texts = {p: e["data"].decode("utf-8", "replace") for p, e in new.items()
         if e["type"] == "file" and e["size"] < 2_000_000 and b"\0" not in e["data"][:4096]}


def started(name):
    if name in wanted or name in hook_enabled:
        return True
    stem = name.rsplit(".", 1)[0]
    if name.endswith(".service") and stem + ".timer" in units:
        return True                                     # a timer starts it
    needle = stem.split("@")[0] + ("@" if "@" in stem else "")
    return any(needle in t for p, t in texts.items() if p != units[name] and not p.endswith(".md"))


for name in sorted(units):
    check("unit started by something: " + name, started(name),
          "add its enable link (etc/systemd/.../*.wants), a hook systemctl line, or what starts it")
for p, target in sorted(links.items()):
    if re.search(r"/[^/]+\.(wants|requires)/[^/]+$", p) and "zeta" in os.path.basename(target):
        full = os.path.normpath(os.path.join(os.path.dirname(p), target))
        check("enable link points to a shipped unit: " + p, full in new, target)

# ------------------------------------------------------------ 4. texts

py, stub = MB.strings_used()
it = {x["en"] for x in json.load(open(MB.I18N_IT, encoding="utf-8"))}
check("every upgrade text translated", not (py | stub) - it, sorted((py | stub) - it)[:5])
check("no stale upgrade translation", not it - py - stub, sorted(it - py - stub)[:5])

# ------------------------------------------------------------ 5. the person's own settings in the plan

import tempfile  # noqa: E402


def plan_in(files, present, keep=""):
    """zeta_upgrade.plan_files() on a test root with these files present."""
    root = tempfile.mkdtemp(prefix="zeta-plan-")
    for path, data in present.items():
        full = os.path.join(root, path.lstrip("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "wb").write(data)
    if keep:
        full = os.path.join(root, U.KEEP_LIST.lstrip("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        open(full, "w").write(keep)
    U.C.root, U.C.test = root, True
    U.C.m = {"files": files, "remove": {}}
    return U.plan_files()


def h(b):
    return hashlib.sha256(b).hexdigest()


OLDV, NEWV = b"old shipped\n", b"new release\n"
files = {}
for p in ("/etc/ufw/user.rules", "/etc/ssh/sshd_config.d/zeta.conf", "/etc/nftables.d/zeta-extra.nft",
          "/etc/zeta/protected-paths", "/etc/zeta/upgrade-keep", "/etc/zeta-other.conf"):
    files[p] = {"type": "file", "policy": "conffile", "mode": 0o644, "sha256": h(NEWV), "size": 12,
                "shipped_before": True, "old": [h(OLDV)]}
files["/etc/ssh/sshd_config.d/zeta-new.conf"] = {"type": "file", "policy": "conffile", "mode": 0o644,
                                                 "sha256": h(NEWV), "size": 12}
acts, _rem = plan_in(files, {p: OLDV for p in files if "zeta-new" not in p})
for p in files:
    want = "replace" if p == "/etc/zeta-other.conf" else "held"
    check("plan: %s %s" % (want, p), acts[p] == want, acts[p])
acts, _rem = plan_in(files, {p: OLDV for p in files if "zeta-new" not in p}, keep="/etc/zeta-other.conf\n")
check("plan: upgrade-keep still read", acts["/etc/zeta-other.conf"] == "held", acts["/etc/zeta-other.conf"])
check("ALWAYS_KEEP in keep_paths", set(U.ALWAYS_KEEP) <= set(U.keep_paths()))

# ------------------------------------------------------------ 5. against the released FROM

FROM, OLD = baseline()
if not OLD:
    skipped += 1
    print("SKIP: no .cache/src-*-release-config here (build computer only): release checks not run")
else:
    plan = MB.compute(CONFIG, OLD, "arm64", "test", FROM)
    old_files = MB.all_files(OLD, FROM)
    check("removed = released files no longer in the tree", set(plan["remove"]) == set(old_files) - set(new))
    for p, e in plan["files"].items():
        if p in old_files:
            check("old checksum kept: " + p, e.get("old") == [old_files[p]["sha256"]])
    # packages: one comment line above each new one (the rule for zeta.list.chroot)
    for arch in ("arm64", "amd64"):
        p = MB.compute(CONFIG, OLD, arch, "test", FROM)["packages"]
        check("new package names valid (%s)" % arch, all(re.match(r"^[a-z0-9][a-z0-9+.:-]+$", n) for n in p["new"]), p["new"])
    lines = open(os.path.join(CONFIG, "package-lists", "zeta.list.chroot"), encoding="utf-8").read().splitlines()
    for name in plan["packages"]["new"]:
        idx = [i for i, l in enumerate(lines) if l.split("#")[0].split() and name in l.split("#")[0].split()]
        ok = False
        for i in idx:
            j = i - 1
            while j >= 0 and lines[j].strip() and not lines[j].lstrip().startswith("#"):
                j -= 1                       # a group of packages under one comment
            ok = ok or (j >= 0 and lines[j].lstrip().startswith("#"))
        check("new package has its comment: " + name, ok or not idx)
    # user migration: every default settings file changed since FROM
    skel_changed = sorted(p for p, e in plan["files"].items()
                          if e["policy"] == "skel" and p in old_files and e["sha256"] != old_files[p]["sha256"])
    defaults = []
    for fn in sorted(glob.glob(os.path.join(MIGRATION, "update-*-0-defaults.json"))):
        d = json.load(open(fn, encoding="utf-8"))
        if d.get("description", "").startswith("ZETA RAYS %s to " % FROM):
            defaults.append((fn, d))
    if skel_changed:
        check("a migration for the users of %s exists (gen_migration.py TO --from %s)" % (FROM, FROM),
              len(defaults) == 1, [f for f, _d in defaults])
    for fn, d in defaults[:1]:
        steps = {s["kind"]: s for s in d["steps"]}
        known = steps.get("skel", {}).get("files", {})
        for p in skel_changed:
            rel = p[len("/etc/skel/"):]
            check("migration knows the %s default of %s" % (FROM, rel),
                  old_files[p]["sha256"] in known.get(rel, []))
        lua = steps.get("lua-append", {})
        base = os.path.join(INCLUDES, lua.get("base", "/missing").lstrip("/"))
        oldlua = os.path.join(OLD, "includes.chroot", "etc", "skel", ".config", "hypr", "hyprland.lua")
        check("hyprland.lua base is the %s one" % FROM, os.path.isfile(base) and
              hashlib.sha256(open(base, "rb").read()).hexdigest() == MB.file_sha(oldlua))
    # every migration file loads and uses known steps
    src = open(os.path.join(INCLUDES, "usr", "libexec", "zeta-migrate-user"), encoding="utf-8").read()
    kinds = set(re.findall(r'"([a-z-]+)": step_', src))
    for fn in sorted(glob.glob(os.path.join(MIGRATION, "*.json"))):
        d = json.load(open(fn, encoding="utf-8"))
        check("migration steps known: " + os.path.basename(fn), all(s["kind"] in kinds for s in d["steps"]))
    # nothing the upgrade writes falls under the person's own settings
    kept = list(U.ALWAYS_KEEP)
    written = [p for p, e in plan["files"].items() if U.is_kept(p, kept)
               and not (p in old_files and e["sha256"] == old_files[p]["sha256"])]
    check("the release does not change ufw, nftables.d, SSH or the lists", not written, written)
    # 4.5 -> 5.0 items of the lead's list (reports/upgrade.md)
    if FROM == "4.5":
        check("zeta-emoji removed", "/usr/local/bin/zeta-emoji" in plan["remove"])
        check("orb.py removed", "/usr/lib/zeta/core/orb.py" in plan["remove"])
        check("first index unit + enable link",
              "/usr/lib/systemd/user/zeta-index-first.service" in plan["files"] and
              links.get("/etc/systemd/user/default.target.wants/zeta-index-first.service") ==
              "/usr/lib/systemd/user/zeta-index-first.service")
        check("never-shipped calendar path unit absent",
              not [p for p in list(plan["files"]) + list(plan["remove"]) if "zeta-calendar-feed.path" in p])
        check("restore point step present", hasattr(U, "restore_points_step"))
        mig = os.path.join(MIGRATION, "update-5.0-waybar.json")
        d = json.load(open(mig, encoding="utf-8")) if os.path.isfile(mig) else {"steps": []}
        check("waybar #privacy migration", any(s["kind"] == "append" and s.get("unless") == "#privacy"
                                               for s in d["steps"]))

# second audit of 10 Dec: the first 5.0 build (delivered, never published)
# counts as the system's own: its files are never taken for the owner's edits
_DELIVERED = os.path.join(ROOT, ".cache", "v50plus", "src-5.0-delivered", "live-build", "config")
if os.path.isdir(os.path.join(_DELIVERED, "includes.chroot")):
    _p = MB.compute(CONFIG, OLD, "arm64", "test", FROM, None, [_DELIVERED])
    _f = _p["files"].get("/etc/nftables.conf") or {}
    check("a file of the first 5.0 build is known as the system's own",
          len(_f.get("old", [])) >= 2 and _f.get("shipped_before"))
    # a file new since FROM stays new for a FROM computer (missing = install
    # it, never "deleted by the owner"), even if the first 5.0 had it
    _new = [p for p, e in _p["files"].items() if p not in _p["old"] and len(e.get("old", [])) >= 1]
    check("files new since FROM are not marked as shipped before",
          _new and not [p for p in _new if _p["files"][p].get("shipped_before")], _new[:3])
    _u = _p["files"].get("/etc/udev/rules.d/90-zeta-battery-limit.rules") or {}
    check("a 5.0 udev rule is new for a 4.5 computer", _u and not _u.get("shipped_before"), _u)
# ------------------------------------------------------------ 6. the later releases the file upgrades

# later releases the file upgrades too (make_bundle.RELEASED_CONFIGS, 6.0: 5.0 and 5.1),
# kept on the build computer only
ALSO = [(v, os.path.join(ROOT, d)) for v, d in sorted(MB.RELEASED_CONFIGS.items(), key=lambda i: MB.version_key(i[0]))
    if os.path.isdir(os.path.join(ROOT, d, "includes.chroot"))]
if not (OLD and ALSO):
    skipped += 1
    print("SKIP: the released 5.0/5.1 configurations are not here: later-release checks not run")
else:
    import gen_migration as GM  # noqa: E402
    import contextlib  # noqa: E402
    import io  # noqa: E402
    import types  # noqa: E402
    known_etc = json.load(open(os.path.join(ROOT, "tools", "apt", "known-etc.json"), encoding="utf-8"))
    later = MB.compute(CONFIG, OLD, "arm64", "test", FROM, None, (), ALSO, known_etc)
    check("accepts FROM and the later releases", later["accepts"] == [FROM] + [v for v, _c in ALSO],
          later["accepts"])
    tree_pk = ZF.packages(os.path.join(CONFIG, "package-lists"), "arm64")
    tree_units = ZF.hook_units(hooks_dir)
    mig = json.load(open(os.path.join(MIGRATION, "update-6.0-0-defaults.json"), encoding="utf-8"))
    skel_known = {s["kind"]: s for s in mig["steps"]}["skel"]["files"]
    for version, config in ALSO:
        shipped = MB.all_files(config, version)
        for p, e in shipped.items():
            m = later["files"].get(p)
            if m is None:
                r = later["remove"].get(p) or {}
                check("%s: no longer shipped, removed from its computers: %s" % (version, p),
                      version in r.get("shipped", []) and e["sha256"] in r.get("old", []), r)
            else:
                check("%s: its copy is the system's own: %s" % (version, p), e["sha256"] in m.get("old", []))
                if m["policy"] == "conffile":
                    check("%s: its /etc copy recorded: %s" % (version, p), m["shipped"].get(version) == e["sha256"])
        rel_pk = ZF.packages(os.path.join(config, "package-lists"), "arm64")
        check("%s: every package new since %s is installed by the upgrade" % (version, version),
              not (tree_pk - rel_pk) - set(later["packages"]["new"]),
              sorted((tree_pk - rel_pk) - set(later["packages"]["new"])))
        check("%s: packages it listed and %s does not are retired" % (version, "the tree"),
              later["packages"]["retired"].get(version) == sorted(rel_pk - tree_pk),
              later["packages"]["retired"].get(version))
        rel_units = ZF.hook_units(os.path.join(config, "hooks", "normal"))
        missing_units = {u for u in tree_units - rel_units - MB.IMAGE_ONLY_UNITS
                         if u[1] not in later["units"].get(u[0], [])}
        check("%s: every service the hooks switch since %s is switched" % (version, version),
              not missing_units, sorted(missing_units))
        # the default settings of its users are known to the 6.0 migration, as
        # shipped and as the text steps of the releases in between leave them
        hashes = GM.also_hashes(os.path.join(config, "includes.chroot", "etc", "skel"),
                                GM.text_steps_between(version, "6.0"))
        tree_skel = {p[len("/etc/skel/"):]: e for p, e in new.items() if p.startswith("/etc/skel/")}
        for rel, found in sorted(hashes.items()):
            if rel in tree_skel and tree_skel[rel]["type"] == "file" and found[-1] != tree_skel[rel]["sha256"]:
                check("%s: its users' untouched %s becomes the 6.0 one" % (version, rel),
                      found[-1] in skel_known.get(rel, []))
    if any(v == "5.1" for v, _c in ALSO):
        retired = later["packages"]["retired"]["5.1"]
        check("5.1: switcheroo-control retired (nothing uses it)", "switcheroo-control" in retired, retired)
        check("5.1 -> 6.0 packages", {"python3-sympy", "python3-holidays", "python3-libzim", "cryptsetup", "gpgv",
                                      "cryptsetup-initramfs", "keyutils"} <= set(later["packages"]["new"]))
        check("wlrctl is in no list and never installed", "wlrctl" not in tree_pk and
              "wlrctl" not in later["packages"]["new"])
        solids = {os.path.basename(p) for p in later["remove"]
                  if p.startswith("/usr/share/zeta/wallpapers/zeta-solid-")}
        sys.path.insert(0, os.path.join(INCLUDES, "usr", "lib", "zeta"))
        from system import wallpaper_choice  # noqa: E402
        check("5.1 solid wallpapers removed = the ones the wallpaper choice maps to colors",
              solids == set(wallpaper_choice.RETIRED_SOLIDS), sorted(solids))
        for p in ("/usr/lib/zeta/intelligence/agent/cap_answers.py", "/usr/share/zeta/i18n-data/answers-ask.json"):
            check("5.1 module replaced in 6.0 removed: " + p, "5.1" in later["remove"].get(p, {}).get("shipped", []))
    # the programs built in the image are required whenever their hook is new or changed
    for fn, attr in (("0400-zeta-hyprbars.hook.chroot", "hyprbars"), ("0410-zeta-pointer.hook.chroot", "pointer")):
        if not MB.same_hook(OLD, fn):
            a = types.SimpleNamespace(hyprbars_so="", pointer_bin="", arch="arm64")
            try:
                with contextlib.redirect_stderr(io.StringIO()):
                    getattr(MB, attr + "_prebuilt")(a, OLD)
                refused = False
            except SystemExit:
                refused = True
            check("bundle refused without the built %s (hook %s changed)" % (attr, fn[:4]), refused)

# off by default: nothing enables ZETA's MCP server or the encyclopedia
enabled_targets = " ".join(list(links.values()) + [u for _v, u in ZF.hook_units(hooks_dir)])
check("MCP server off by default (no enable link, no hook line)", "zeta-mcp" not in enabled_targets)
check("encyclopedia off by default (no enable link, no hook line)", "encyclopedia" not in enabled_targets)
check("the update check reaches every user (global wants link)",
      links.get("/etc/systemd/user/default.target.wants/zeta-update-event.path") ==
      "/usr/lib/systemd/user/zeta-update-event.path")
print("%d passed, %d failed%s" % (passed, failed, ", %d skipped" % skipped if skipped else ""))
sys.exit(1 if failed else 0)
