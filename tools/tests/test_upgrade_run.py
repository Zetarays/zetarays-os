#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The whole in-place upgrade, run for real in a test root: the .run file is
built from the tree (tools/upgrade/make_bundle.py) against the released
configuration of the previous version, a computer of that version is laid
out in a temporary folder (its files exactly as the release shipped them,
plus a user, a NAS folder, firewall and SSH settings of its owner), and the
.run upgrades it with --root (system commands are only printed, nothing
outside the folder is touched). Then: a second run, rollback.sh, a test run
(--dry-run), a failure in the middle, and the users' settings migration.

Needs .cache/src-FROM-release-config (build computer only): skipped without.
The names and paths of the fake computer are generic examples.

    python3 tools/tests/test_upgrade_run.py
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tools", "upgrade"))
import make_bundle as MB  # noqa: E402

INCLUDES = os.path.join(ROOT, "live-build", "config", "includes.chroot")
TO = "5.0"
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail if detail != "" else "")


def baseline():
    found = []
    for d in glob.glob(os.path.join(ROOT, ".cache", "src-*-release-config")):
        v = os.path.basename(d)[len("src-"):-len("-release-config")]
        if re.match(r"^\d+\.\d+$", v):
            found.append((tuple(int(x) for x in v.split(".")), v, d))
    return max(found)[1:] if found else (None, None)


FROM, OLD = baseline()
if not OLD:
    print("SKIP: no .cache/src-*-release-config here (build computer only)")
    sys.exit(0)

TMP = tempfile.mkdtemp(prefix="zeta-upgrade-run-")


def put(root, path, text, mode=0o644):
    full = os.path.join(root, path.lstrip("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
    os.chmod(full, mode)


def sha_of(full):
    if os.path.islink(full):
        return "link:" + os.readlink(full)
    with open(full, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def snapshot(root, skip=("var/backups/", "var/lib/zeta/", "var/log/", "run/")):
    out = {}
    for base, dirs, files in os.walk(root):
        for name in files + [d for d in dirs if os.path.islink(os.path.join(base, d))]:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, root)
            if not rel.startswith(skip):
                out[rel] = sha_of(full)
    return out


# ------------------------------------------------------------ the bundle

RUN = os.path.join(TMP, "zetarays-%s-upgrade-arm64.run" % TO)
cmd = [sys.executable, os.path.join(ROOT, "tools", "upgrade", "make_bundle.py"), "--arch", "arm64",
       "--to", TO, "--from", FROM, "--old-config", OLD, "--out", RUN]
if os.path.isfile(os.path.join(ROOT, "cache", "kitten", "kitten_tts_2_mini.onnx")):
    cmd += ["--kitten", os.path.join(ROOT, "cache", "kitten")]
b = subprocess.run(cmd, capture_output=True, text=True)
check("bundle built", b.returncode == 0 and os.path.isfile(RUN), b.stderr[-800:])
if b.returncode != 0:
    print("%d passed, %d failed" % (passed, failed))
    sys.exit(1)
UNPACK = os.path.join(TMP, "payload")
os.makedirs(UNPACK)
with open(RUN, "rb") as f:
    head = f.read(4096).decode("utf-8", "replace")
offset = int(re.search(r"ZU_OFFSET=(\d+)", head).group(1))
subprocess.run("tail -c +%d %s | tar -xf - -C %s" % (offset + 1, RUN, UNPACK), shell=True, check=True)
manifest = json.load(open(os.path.join(UNPACK, "manifest.json"), encoding="utf-8"))
check("manifest from/to", manifest["from"] == FROM and manifest["to"] == TO)
new_files = MB.all_files(os.path.join(ROOT, "live-build", "config"), TO)
check("manifest has every tree file", set(new_files) <= set(manifest["files"]),
      sorted(set(new_files) - set(manifest["files"]))[:5])
print("bundle: %d files, %d removed, new packages: %s, optional models: %s" % (
    len(manifest["files"]), len(manifest["remove"]), " ".join(manifest["packages"]["new"]),
    manifest.get("optional_models")))

# ------------------------------------------------------------ a computer of FROM

UID = "1000"
HOME = "/home/demo"
NAS = "/srv/nas/media"
USER_RULES = "### tuple ### allow tcp 8096 0.0.0.0/0 any 192.168.1.0/24 in\n"


def computer(name, old_switch="", changed_nft=False):
    root = os.path.join(TMP, name)
    for path, e in MB.all_files(OLD, FROM).items():
        full = os.path.join(root, path.lstrip("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        if e["type"] == "link":
            os.symlink(e["target"], full)
        else:
            put(root, path, e["data"], e["mode"])
    rel = ('PRETTY_NAME="ZETA RAYS OS %s"\nNAME="ZETA RAYS OS"\nVERSION_ID="%s"\nVERSION="%s"\n'
           'ID=zeta\nID_LIKE=debian\n' % (FROM, FROM, FROM))
    put(root, "/etc/os-release", rel)
    put(root, "/usr/lib/os-release", rel)
    put(root, "/etc/issue", "ZETA RAYS OS %s \\n \\l\n" % FROM)
    put(root, "/etc/passwd", "root:x:0:0:root:/root:/bin/bash\ndemo:x:%s:%s:Demo:%s:/bin/bash\n" % (UID, UID, HOME))
    # the owner's data and settings (must come out byte for byte the same)
    put(root, NAS + "/films/film.mkv", "x" * 5000)
    put(root, NAS + "/music/song.flac", "y" * 3000)
    put(root, "/etc/zeta/protected-paths", NAS + "\n")
    put(root, "/etc/zeta/upgrade-keep", "# kept as they are\n/etc/xdg/mimeapps.list\n")
    put(root, "/etc/fstab", "UUID=1111 / ext4 defaults 0 1\nUUID=2222 %s ext4 defaults,nofail 0 2\n" % NAS)
    put(root, "/proc/self/mounts", "/dev/x / ext4 rw 0 0\n/dev/y %s ext4 rw 0 0\n" % NAS)
    put(root, "/etc/jellyfin/system.xml", "<ServerConfiguration><PublicPort>8096</PublicPort></ServerConfiguration>\n")
    put(root, "/etc/samba/smb.conf", "[media]\n   path = %s\n   read only = yes\n" % NAS)
    put(root, "/etc/ssh/sshd_config", "Include /etc/ssh/sshd_config.d/*.conf\nPort 22\n")
    put(root, "/etc/nftables.d/zeta-ssh.nft", "add element inet zeta lan_access { 22 }\n")
    put(root, "/etc/nftables.d/my-media.nft", "add rule inet zeta input tcp dport 8096 accept\n")
    with open(os.path.join(root, "etc/ufw/user.rules"), "a") as f:
        f.write(USER_RULES)
    with open(os.path.join(root, "etc/xdg/mimeapps.list"), "a") as f:
        f.write("[Default Applications]\nimage/png=org.example.viewer.desktop\n")
    if changed_nft:
        with open(os.path.join(root, "etc/nftables.conf"), "a") as f:
            f.write("# my own line\n")
    if old_switch:
        put(root, HOME + "/.config/zeta/snapshot-before-update", old_switch)
    return root


def upgrade(root, *extra, env=None):
    e = dict(os.environ, LANG="C.UTF-8", LANGUAGE="", LC_ALL="")
    e.update(env or {})
    p = subprocess.run(["bash", RUN, "--root=" + root, "--no-apt", "--lang=en"] + list(extra),
                       capture_output=True, text=True, env=e, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout + p.stderr


OWNER = ["srv/nas/media/films/film.mkv", "srv/nas/media/music/song.flac", "etc/zeta/protected-paths",
         "etc/zeta/upgrade-keep", "etc/fstab", "etc/jellyfin/system.xml", "etc/samba/smb.conf",
         "etc/ssh/sshd_config", "etc/nftables.d/zeta-ssh.nft", "etc/nftables.d/my-media.nft",
         "etc/ufw/user.rules", "etc/ufw/user6.rules", "etc/xdg/mimeapps.list"]

# ------------------------------------------------------------ A: test run changes nothing

a = computer("dry")
before = snapshot(a)
rc, out = upgrade(a, "--dry-run")
check("dry run rc 0", rc == 0, out[-1500:])
check("dry run says nothing changed", "Test run finished: nothing was changed." in out, out[-800:])
check("dry run changed nothing", snapshot(a) == before)
check("dry run lists the removal of zeta-emoji", "zeta-emoji" in out)

# ------------------------------------------------------------ B: the upgrade

b_root = computer("up", old_switch="1\n", changed_nft=True)
before = snapshot(b_root)
rc, out = upgrade(b_root, "--yes")
open(os.path.join(TMP, "upgrade-output.txt"), "w").write(out)
check("upgrade rc 0", rc == 0, out[-2000:])
check("upgrade finished", "ZETA RAYS %s is installed." % TO in out, out[-800:])
after = snapshot(b_root)
osr = open(os.path.join(b_root, "etc/os-release")).read()
check("os-release now TO", 'VERSION_ID="%s"' % TO in osr and "ID=zeta" in osr, osr)
for path, e in manifest["files"].items():
    rel = path.lstrip("/")
    if rel in ("etc/nftables.conf", "etc/xdg/mimeapps.list"):
        continue
    want = ("link:" + e["target"]) if e["type"] == "link" else e["sha256"]
    if e["policy"] == "conffile" and e.get("shipped_before") and e["sha256"] in e.get("old", []):
        continue                                    # unchanged by the release: the computer's copy stays
    check("installed: " + path, after.get(rel) == want)
for path in manifest["remove"]:
    check("removed: " + path, path.lstrip("/") not in after)
gone_dirs = sorted({os.path.dirname(p) for p in manifest["remove"]
                    if p.startswith(("/usr/share/zeta/", "/usr/lib/zeta/"))
                    and os.path.dirname(p) not in ("/usr/share/zeta", "/usr/lib/zeta")
                    and not any(f.startswith(os.path.dirname(p) + "/") for f in manifest["files"])})
print("folders emptied by the removals: %s" % (" ".join(gone_dirs) or "none"))
for d in gone_dirs:
    full = os.path.join(b_root, d.lstrip("/"))
    if os.path.isdir(full):
        check("folder left empty by the removals is gone: " + d, os.listdir(full) != [], os.listdir(full))
    else:
        check("folder left empty by the removals is gone: " + d, True)
for rel in OWNER:
    check("owner's file untouched: " + rel, after.get(rel) == before.get(rel))
check("changed firewall kept", after["etc/nftables.conf"] == before["etc/nftables.conf"])
check("new firewall next to it", "etc/nftables.conf.dpkg-dist" in after)
check("firewall note shown", "The phone link and the hotspot need the rules" in out)
check("upgrade-keep file held", "etc/xdg/mimeapps.list.dpkg-dist" in after and
      after["etc/xdg/mimeapps.list"] == before["etc/xdg/mimeapps.list"])
check("SSH port untouched", "Port 22" in open(os.path.join(b_root, "etc/ssh/sshd_config")).read())
check("enable link of the first index",
      os.readlink(os.path.join(b_root, "etc/systemd/user/default.target.wants/zeta-index-first.service"))
      == "/usr/lib/systemd/user/zeta-index-first.service")
conf = open(os.path.join(b_root, "etc/zeta/restore-points.conf")).read()
check("restore points on as the old switch was", "enabled=1" in conf, conf)
check("settings unchanged line", "Firewall, SSH, disks and media server settings: unchanged" in out, out[-1500:])
check("protected data intact", "Protected data intact: " + NAS in out)
check("no PROTECTED DATA CHANGED", "PROTECTED DATA CHANGED" not in out and "!!!" not in out,
      [l for l in out.splitlines() if "!!!" in l][:3])
check("optional model offered", all(m in out for m in manifest.get("optional_models", [])))
state = json.load(open(glob.glob(os.path.join(b_root, "var/lib/zeta/upgrade-*/state.json"))[0]))
check("state done", state.get("status") == "done" and state.get("protected_data") == "intact"
      and state.get("settings") == "unchanged", state)
if manifest["files"].get("/usr/share/zeta/voices/kitten/kitten_tts_2_mini.onnx"):
    check("Kitten voices installed", "usr/share/zeta/voices/kitten/kitten_tts_2_mini.onnx" in after)
new_pk = manifest["packages"]["new"]
check("new packages planned", all(p in out for p in new_pk), new_pk)

# a second run repairs, changes nothing more
rc2, out2 = upgrade(b_root, "--yes")
check("second run rc 0", rc2 == 0, out2[-800:])
check("second run: already upgraded", "already upgraded" in out2)
check("second run: nothing new", re.search(r"ZETA RAYS files: 0 new, 0 changed", out2) is not None,
      [l for l in out2.splitlines() if "ZETA RAYS files:" in l])
check("second run changed nothing", snapshot(b_root) == after)

# rollback.sh puts the FROM files back
bk = glob.glob(os.path.join(b_root, "var/backups/zeta-rays-%s-*" % FROM))
check("one backup folder", len(bk) == 1, bk)
r = subprocess.run(["bash", os.path.join(bk[0], "rollback.sh")], capture_output=True, text=True,
                   env=dict(os.environ, ZETA_ROOT=b_root))
check("rollback rc 0", r.returncode == 0, r.stdout[-800:] + r.stderr[-800:])
back = snapshot(b_root)
diff = sorted(p for p in set(before) | set(back) if before.get(p) != back.get(p))
check("rollback restores every file (and removes the new ones)", not diff, diff[:10])
for d in gone_dirs:
    check("rollback recreates the removed folder: " + d, os.path.isdir(os.path.join(b_root, d.lstrip("/"))))

# ------------------------------------------------------------ C: old switch off, pristine firewall

c = computer("off")
rc, out = upgrade(c, "--yes")
check("upgrade C rc 0", rc == 0, out[-1500:])
conf = open(os.path.join(c, "etc/zeta/restore-points.conf")).read()
check("restore points off as before", "enabled=0" in conf, conf)
check("pristine firewall replaced", sha_of(os.path.join(c, "etc/nftables.conf")) ==
      manifest["files"]["/etc/nftables.conf"]["sha256"])
check("no firewall note", "The phone link and the hotspot need the rules" not in out)

# ------------------------------------------------------------ D: a failure in the middle

d = computer("fail")
before = snapshot(d)
rc, out = upgrade(d, "--yes", env={"ZETA_UPGRADE_FAIL_AT": "40"})
check("failure rc 1", rc == 1, out[-800:])
check("failure rolled back", "did not complete" in out)
back = snapshot(d)
diff = sorted(p for p in set(before) | set(back) if before.get(p) != back.get(p))
check("failure leaves the files as before", not diff, diff[:10])

# ------------------------------------------------------------ E: the users' settings (zeta-migrate-user)

skel_old = os.path.join(OLD, "includes.chroot", "etc", "skel")
skel_new = os.path.join(INCLUDES, "etc", "skel")
home = os.path.join(TMP, "home-demo")
shutil.copytree(skel_old, home, symlinks=True)
with open(os.path.join(home, ".config/waybar/style.css"), "a") as f:
    f.write("\n/* my own bar color */\nwindow#waybar { background: #102030; }\n")
with open(os.path.join(home, ".config/hypr/hyprland.lua"), "a") as f:
    f.write('\n-- my own key\nhl.bind(mod .. " + PERIOD", hl.dsp.exec_cmd("zeta-emoji"))\n')
src = open(os.path.join(INCLUDES, "usr/libexec/zeta-migrate-user"), encoding="utf-8").read()
mig_dir = os.path.join(TMP, "migration")
shutil.copytree(os.path.join(INCLUDES, "usr/share/zeta/migration"), mig_dir)
# the 4.5 -> 5.0 migration files only (earlier ones ran in earlier releases)
for fn in os.listdir(mig_dir):
    if fn.endswith(".json") and not fn.startswith("update-%s-" % TO):
        os.remove(os.path.join(mig_dir, fn))
for fn in glob.glob(os.path.join(mig_dir, "update-%s-*.json" % TO)):
    t = open(fn, encoding="utf-8").read().replace("/usr/share/zeta/migration", mig_dir)
    open(fn, "w", encoding="utf-8").write(t)
src = src.replace('"/etc/skel"', repr(skel_new)).replace('"/usr/share/zeta/migration"', repr(mig_dir))
script = os.path.join(TMP, "zeta-migrate-user")
open(script, "w", encoding="utf-8").write(src)
p = subprocess.run([sys.executable, script], capture_output=True, text=True, env=dict(os.environ, HOME=home))
check("migration rc 0", p.returncode == 0, p.stdout + p.stderr)
css = open(os.path.join(home, ".config/waybar/style.css")).read()
check("changed style.css keeps the user's rule", "#102030" in css)
check("changed style.css gets #privacy once", css.count("#privacy {") == 1, css[-400:])
cfg = open(os.path.join(home, ".config/waybar/config.jsonc")).read()
check("untouched config.jsonc replaced", cfg == open(os.path.join(skel_new, ".config/waybar/config.jsonc")).read())
idle = open(os.path.join(home, ".config/hypr/hypridle.conf")).read()
check("untouched hypridle.conf replaced", "zeta-screentime-mark" in idle)
lua = open(os.path.join(home, ".config/hypr/hyprland.lua")).read()
check("changed hyprland.lua: new keys added", 'zeta-core --talk' in lua and "/usr/libexec/zeta-captions" in lua
      and "ZETA RAYS %s" % TO in lua)
check("changed hyprland.lua: user's key kept, zeta-emoji renamed",
      'hl.bind(mod .. " + PERIOD", hl.dsp.exec_cmd("zeta-panel emoji"))' in lua and '"zeta-emoji"' not in lua)
check("migration backup kept", os.path.isfile(os.path.join(home, ".local/state/zeta/migration-backup/.config/waybar/style.css")))
p2 = subprocess.run([sys.executable, script], capture_output=True, text=True, env=dict(os.environ, HOME=home))
check("migration runs once", p2.returncode == 0 and p2.stdout.strip() == "", p2.stdout)

if os.environ.get("ZETA_TEST_KEEP"):
    print("kept: " + TMP)
else:
    shutil.rmtree(TMP, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
