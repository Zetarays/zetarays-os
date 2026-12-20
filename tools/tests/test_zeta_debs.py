#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/make-zeta-debs.py: the Software Update packages.

1. Always (plain Python, this Mac and Linux): the maintainer scripts (text,
   `sh -n`, preinst run on a 4.5, 5.1 and 6.0 tree), which files dpkg owns,
   the release package and its dependency on the desktop package, a missing
   built program stopping the build.
2. With the released 5.0/5.1 configurations (build computer only): the
   arm64 desktop package built with fake built programs: Architecture,
   Depends (new packages, patched Hyprland), no dpkg conffile, nothing owned
   under /etc, the built programs and the upgrade engine inside, the
   manifest (releases, removed 5.x files, retired packages, /etc copies),
   the restore point of the APT hook in both releases.
3. Then a 5.0 and a 5.1 computer laid out from their releases get the
   package as dpkg would (preinst, unpack, postinst in test mode): the
   owner's /etc change kept with a .dpkg-dist, an /etc file the owner
   deleted stays deleted, new files with their modes, 5.x files removed,
   new path units started, version raised, retire scheduled; a second
   postinst changes nothing.
`dpkg-deb --info/--contents` run only where dpkg exists (Linux); elsewhere
the preinst version comparison uses a small stand-in for dpkg.
"""
import importlib.util
import io
import json
import lzma
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
TOOL = os.path.join(ROOT, "tools", "make-zeta-debs.py")
spec = importlib.util.spec_from_file_location("make_zeta_debs", TOOL)
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)
MB, ZF = D.MB, D.zf
HAVE_DPKG = bool(shutil.which("dpkg"))
V = "9.9.9"           # the version the test packages get
failed = 0


def check(name, cond, detail=""):
    global failed
    print(("ok   " if cond else "FAIL ") + name + ("" if cond else ": " + str(detail)[:600]))
    if not cond:
        failed += 1


def ar_members(path):
    data = open(path, "rb").read()
    assert data[:8] == b"!<arch>\n"
    pos, out = 8, {}
    while pos < len(data):
        head = data[pos:pos + 60]
        name = head[:16].decode().strip().rstrip("/")
        size = int(head[48:58].decode().strip())
        out[name] = data[pos + 60:pos + 60 + size]
        pos += 60 + size + (size % 2)
    return out


def tar_members(blob):
    with tarfile.open(fileobj=io.BytesIO(lzma.decompress(blob))) as t:
        return {m.name: (m, t.extractfile(m).read() if m.isfile() else None) for m in t.getmembers()}


def fake_elf(folder, name, machine=183):
    path = os.path.join(folder, name)
    data = bytearray(b"\x7fELF" + b"\0" * 60)
    data[18:20] = machine.to_bytes(2, "little")
    open(path, "wb").write(bytes(data) + name.encode())
    return path


def os_release(root, version):
    os.makedirs(os.path.join(root, "etc"), exist_ok=True)
    open(os.path.join(root, "etc", "os-release"), "w").write(
        'PRETTY_NAME="ZETA RAYS OS %s"\nNAME="ZETA RAYS OS"\nVERSION_ID="%s"\nVERSION="%s"\n'
        'VERSION_CODENAME=trixie\nID=debian\n' % (version, version, version))


FAKE_DPKG = """#!/bin/sh
# dpkg --compare-versions A ge B, for numbers with dots (where dpkg is missing)
[ "$1" = --compare-versions ] && [ "$3" = ge ] || exit 2
exec python3 -c 'import sys
key = lambda v: tuple(int(x) for x in v.split(".")) if v else ()
sys.exit(0 if key(sys.argv[1]) >= key(sys.argv[2]) else 1)' "$2" "$4"
"""


def script(text, root, *args):
    env = dict(os.environ, DPKG_ROOT=root, PATH=FAKE_BIN + os.pathsep + os.environ["PATH"])
    return subprocess.run(["sh", "-c", text, "script"] + list(args), capture_output=True, text=True, env=env)


if not os.path.exists(D.KEYRING):
    print("skip: no repository key in this checkout")
    sys.exit(0)
FAKE_BIN = tempfile.mkdtemp(prefix="zeta-debs-bin-")
if not HAVE_DPKG:
    open(os.path.join(FAKE_BIN, "dpkg"), "w").write(FAKE_DPKG)
    os.chmod(os.path.join(FAKE_BIN, "dpkg"), 0o755)

# ------------------------------------------------------------ 1. always
scripts = D.maintainer_scripts(V, ["5.0", "5.1"], "arm64")
pre, post = scripts["preinst"], scripts["postinst"]
check("scripts: every placeholder filled", "@" not in pre and "@" not in post, [pre, post])
for name, text in scripts.items():
    r = subprocess.run(["sh", "-n"], input=text, capture_output=True, text=True)
    check("scripts: %s is valid sh" % name, r.returncode == 0, r.stderr)
check("preinst: accepts 5.0 and 5.1, refuses older", 'case " 5.0 5.1 "' in pre and "ge 5.0" in pre)
check("preinst: restore point helper first, never stopping",
      "/usr/libexec/zeta-restore-point apt </dev/null || true" in pre)
check("preinst: names the upgrade file", "zetarays-%s-upgrade-arm64.run" % V in pre)
check("postinst: runs the shared engine", '/usr/share/zeta-rays-desktop/deb_apply.py" configure --root' in post)
check("owned: ZETA files outside /etc",
      D.owned_by_package("usr/lib/zeta/hypr/hyprbars.so") and D.owned_by_package("usr/libexec/zeta-pointer")
      and D.owned_by_package("usr/local/bin/zeta"))
check("not owned: /etc and files a Debian package may ship",
      not D.owned_by_package("etc/zeta/protected-paths") and
      not D.owned_by_package("usr/share/icons/hicolor/scalable/actions/view-compact-symbolic.svg"))
check("system version of a rebuild", D._os_version("6.0-2") == "6.0")

with tempfile.TemporaryDirectory() as tmp:
    for version, want in (("5.1", 0), ("4.5", 1), ("6.0", 0)):
        root = os.path.join(tmp, version)
        os_release(root, version)
        r = script(pre, root, "upgrade", "5.1")
        check("preinst on %s: exit %d" % (version, want), r.returncode == want, r.stdout + r.stderr)
        check("preinst on %s: writes nothing" % version, os.listdir(root) == ["etc"], os.listdir(root))
        if version == "4.5":
            check("preinst on 4.5: says to use the .run", ".run instead" in r.stderr, r.stderr)

    try:
        D.built_programs(tmp, ["arm64"])
        stopped = False
    except SystemExit as e:
        stopped = e.code == 1
    check("a missing built program stops the build", stopped)

    out = os.path.join(tmp, "debs")
    os.makedirs(out)
    D.release_package(out, V, True)
    control = tar_members(ar_members(os.path.join(out, "zeta-rays-release_%s~update_all.deb" % V))["control.tar.xz"])
    text = control["./control"][1].decode()
    check("release depends on the desktop package",
          "Depends: zeta-rays-desktop (>= %s)" % V in text)
    check("the repository's release package has its own version (AUD-4b L3)", "Version: %s~update\n" % V in text, text)
    D.release_package(out, V, False)
    control = tar_members(ar_members(os.path.join(out, "zeta-rays-release_%s_all.deb" % V))["control.tar.xz"])
    check("without --desktop-dep: no dependency, version V (image, upgrade file)",
          b"Depends:" not in control["./control"][1] and ("Version: %s\n" % V).encode() in control["./control"][1])
    check("V~update sorts below V and above the release before",
          D.release_version("6.0", True) == "6.0~update" and D.release_version("6.0", False) == "6.0")
    if HAVE_DPKG:
        cmp = lambda a, op, b: subprocess.run(["dpkg", "--compare-versions", a, op, b]).returncode == 0
        check("dpkg: 5.1 < 6.0~update < 6.0 < 6.1~update",
              cmp("5.1", "lt", "6.0~update") and cmp("6.0~update", "lt", "6.0") and cmp("6.0", "lt", "6.1~update"))
    D.build(out, "zeta-test-protected", V, ("t", "t"), {}, protected=True)
    control = tar_members(ar_members(os.path.join(out, "zeta-test-protected_%s_all.deb" % V))["control.tar.xz"])
    check("build: Protected: yes when asked", b"\nProtected: yes\n" in control["./control"][1])
    D.build(out, "zeta-test-plain", V, ("t", "t"), {})
    control = tar_members(ar_members(os.path.join(out, "zeta-test-plain_%s_all.deb" % V))["control.tar.xz"])
    check("build: not protected by default", b"Protected:" not in control["./control"][1])

    # one folder for the packages of a version (AUD-4b L2)
    check("debs folder: out/debs-VERSION", D.debs_dir("6.0") == os.path.join(ROOT, "out", "debs-6.0"))
    repo_src = open(os.path.join(ROOT, "tools", "make-apt-repo.py")).read()
    check("make-apt-repo reads out/debs-VERSION by default", '"debs-" + open(os.path.join(ROOT, "VERSION"))'
          in repo_src and 'os.path.join(ROOT, "out", "debs"))' not in repo_src)
    build_all = open(os.path.join(ROOT, "tools", "build-all.sh")).read()
    check("build-all: the repository's release package name",
          "zeta-rays-release_${VERSION}~update_all.deb" in build_all)
    check("build-all: delivers the packages with the images", "for f in $IMAGES $DEBS; do" in build_all
          and 'mkdir -p "$DEST/debs-$VERSION"' in build_all)

# ------------------------------------------------------------ 2. the desktop package
RELEASES = [(v, os.path.join(ROOT, d)) for v, d in sorted(MB.RELEASED_CONFIGS.items(),
                                                          key=lambda i: MB.version_key(i[0]))]
if not all(os.path.isdir(os.path.join(c, "includes.chroot")) for _v, c in RELEASES):
    print("SKIP: the released configurations are not here (build computer only): parts 2 and 3 not run")
    shutil.rmtree(FAKE_BIN, ignore_errors=True)
    print("\nall passed" if not failed else "\n%d FAILED" % failed)
    sys.exit(1 if failed else 0)

TMP = tempfile.mkdtemp(prefix="zeta-debs-")
try:
    built = {"hyprbars": fake_elf(TMP, "hyprbars-arm64.so"), "pointer": fake_elf(TMP, "zeta-pointer-arm64")}
    try:
        D.desktop_package(TMP, V, "arm64", {"hyprbars": fake_elf(TMP, "x86.so", 62), "pointer": built["pointer"]})
        wrong = False
    except SystemExit:
        wrong = True
    check("a built program of another architecture stops the build", wrong)
    deb = D.desktop_package(TMP, V, "arm64", built)
    check("named for its architecture", os.path.basename(deb) == "zeta-rays-desktop_%s_arm64.deb" % V, deb)
    members = ar_members(deb)
    ctl = tar_members(members["control.tar.xz"])
    data = tar_members(members["data.tar.xz"])
    control = ctl["./control"][1].decode()
    fields = dict(l.split(": ", 1) for l in control.splitlines() if ": " in l and not l.startswith(" "))
    depends = [d.strip() for d in fields.get("Depends", "").split(",")]
    check("control: Architecture arm64", fields.get("Architecture") == "arm64", control)
    new_pk = sorted(ZF.packages(os.path.join(MB.CONFIG, "package-lists"), "arm64")
                    - ZF.packages(os.path.join(RELEASES[0][1], "package-lists"), "arm64"))
    check("control: Depends on every package new since 5.0",
          new_pk and all(p in depends for p in new_pk), (new_pk, depends))
    for p in ("python3-sympy", "python3-holidays", "python3-libzim", "cryptsetup", "cryptsetup-initramfs",
              "keyutils", "gpgv"):
        check("control: Depends on %s" % p, p in depends, depends)
    check("control: python3 for postinst", "python3" in depends)
    check("control: the patched Hyprland of 5.0/5.1 (4.5 keeps it back)",
          "hyprland (>= %s)" % MB.HYPRLAND_RELEASED["5.1"] in depends and "+zeta3" in MB.HYPRLAND_RELEASED["5.1"],
          depends)
    check("control: switcheroo-control no longer wanted", not [d for d in depends if "switcheroo" in d])
    check("control: no dpkg conffiles", "./conffiles" not in ctl, sorted(ctl))
    check("control: Protected, never autoremoved with zeta-rays-release (AUD-4b M2)",
          fields.get("Protected") == "yes", control)
    check("control: preinst and postinst", "./preinst" in ctl and "./postinst" in ctl and
          ctl["./preinst"][0].mode == 0o755, sorted(ctl))
    check("data: owns nothing under /etc", not [n for n in data if n.startswith("./etc/")])
    bars = data.get("./usr/lib/zeta/hypr/hyprbars.so")
    ptr = data.get("./usr/libexec/zeta-pointer")
    check("data: the built title bars plugin, 0644",
          bars and bars[1] == open(built["hyprbars"], "rb").read() and bars[0].mode == 0o644)
    check("data: the built pointer helper, 0755",
          ptr and ptr[1] == open(built["pointer"], "rb").read() and ptr[0].mode == 0o755)
    for name in D.ENGINE:
        got = data.get("." + D.DESKTOP_DIR + "/" + name)
        check("data: %s is the tree's copy" % name,
              got and got[1] == open(os.path.join(D.UPGRADE, name), "rb").read())
    mig = [n for n in data if n.startswith("./usr/share/zeta/migration/update-6.0-")]
    check("data: the users' 6.0 migrations and zeta-migrate-user (next login)",
          len(mig) >= 4 and "./usr/libexec/zeta-migrate-user" in data, mig)
    manifest = json.loads(data["." + D.DESKTOP_DIR + "/manifest.json"][1])
    check("manifest: upgrades 5.0 and 5.1", manifest["accepts"] == ["5.0", "5.1"], manifest["accepts"])
    check("manifest: ufw rules completed by the image are not shipped",
          not [p for p in manifest["files"] if p.startswith("/etc/ufw/")])
    early = manifest["files"].get("/etc/default/earlyoom", {})
    check("manifest: /etc copies of both releases (earlyoom)",
          set(early.get("shipped", {})) == {"5.0", "5.1"}, early)
    check("manifest: the 6.0 ollama.service", "/etc/systemd/system/ollama.service" in manifest["files"])
    removed = manifest["remove"]
    gone = ["/usr/lib/zeta/intelligence/agent/cap_answers.py", "/usr/share/zeta/i18n-data/answers-ask.json"]
    for w in ("zeta-circuit-core", "zeta-goddess", "zeta-rays", "zeta-red-waves", "zeta-terminal") + tuple(
            "zeta-solid-" + c for c in ("black", "blue", "green", "purple", "red", "white")):
        gone += ["/usr/share/zeta/wallpapers/%s.jpg" % w, "/usr/share/zeta/wallpapers/thumbnails/%s.jpg" % w]
    check("manifest: the 5.x files 6.0 dropped are removed", all(p in removed for p in gone),
          [p for p in gone if p not in removed])
    check("manifest: switcheroo-control retired on 5.0 and 5.1",
          all("switcheroo-control" in manifest["packages"]["retired"].get(v, []) for v in ("5.0", "5.1")))
    with tarfile.open(fileobj=io.BytesIO(data["." + D.DESKTOP_DIR + "/files.tar.gz"][1])) as t:
        stored = {"/" + m.name for m in t.getmembers()}
    check("files.tar.gz holds exactly the files of the manifest", stored == set(manifest["files"]),
          sorted(stored ^ set(manifest["files"]))[:5])
    owned = {n[1:] for n, (m, _b) in data.items() if m.isfile() or m.issym()}
    check("no file both owned by dpkg and copied by postinst", not (owned & set(manifest["files"])))
    for v, config in RELEASES:
        hook = open(os.path.join(config, "includes.chroot", "etc/apt/apt.conf.d/80zeta-restore-point")).read()
        check("%s: the APT hook makes a restore point before dpkg runs" % v,
              "DPkg::Pre-Invoke" in hook and "/usr/libexec/zeta-restore-point apt" in hook and
              os.path.isfile(os.path.join(config, "includes.chroot", "usr/libexec/zeta-restore-point")))
    if HAVE_DPKG and shutil.which("dpkg-deb"):
        for opt in ("--info", "--contents"):
            r = subprocess.run(["dpkg-deb", opt, deb], capture_output=True, text=True)
            check("dpkg-deb %s reads it" % opt, r.returncode == 0, r.stderr)
        r = subprocess.run(["dpkg-deb", "-f", deb, "Architecture"], capture_output=True, text=True)
        check("dpkg-deb: Architecture arm64", r.stdout.strip() == "arm64", r.stdout)
    else:
        print("skip dpkg-deb checks: no dpkg-deb here")

    # -------------------------------------------------------- 3. a 5.0 and a 5.1 computer
    def lay_out(root, version, config):
        tree = ZF.collect(os.path.join(config, "includes.chroot"), version)
        tree.update(MB.generated(config, version))
        for path, e in tree.items():
            dest = root + path
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if e["type"] == "link":
                os.symlink(e["target"], dest)
            else:
                with open(dest, "wb") as f:
                    f.write(e["data"])
                os.chmod(dest, e["mode"])
        os_release(root, version)
        open(os.path.join(root, "etc", "issue"), "w").write("ZETA RAYS OS %s \\n \\l\n" % version)
        os.makedirs(os.path.join(root, "usr/share/zeta"), exist_ok=True)
        open(os.path.join(root, "usr/share/zeta/version"), "w").write(version + "\n")
        return tree

    def unpack(root):
        """What dpkg does between preinst and postinst."""
        for name, (m, blob) in sorted(data.items()):
            dest = os.path.join(root, name[2:])
            if m.isdir():
                os.makedirs(dest, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.lexists(dest):
                os.unlink(dest)
            if m.issym():
                os.symlink(m.linkname, dest)
            else:
                with open(dest, "wb") as f:
                    f.write(blob)
                os.chmod(dest, m.mode)

    def sha(path):
        return MB.file_sha(path) if os.path.isfile(path) else None

    new_tree = MB.all_files(MB.CONFIG, V)
    for version, config in RELEASES:
        root = os.path.join(TMP, "computer-" + version)
        tree = lay_out(root, version, config)
        early = root + "/etc/default/earlyoom"
        with open(early, "a") as f:
            f.write("# the owner's line\n")
        deleted = "/etc/systemd/system/zeta-alarm-wake.service"
        if version == "5.1":
            os.unlink(root + deleted)
        r = script(pre, root, "upgrade" if version == "5.1" else "install", version)
        check("%s: preinst" % version, r.returncode == 0, r.stderr)
        unpack(root)
        r = script(post, root, "configure", "")
        out = r.stdout + r.stderr
        check("%s: postinst" % version, r.returncode == 0, out[-1500:])
        check("%s: header names the computer's release" % version, "ZETA RAYS %s -> %s" % (version, V) in out, out[:300])
        check("%s: the owner's earlyoom kept, the new one next to it" % version,
              "# the owner's line" in open(early).read() and
              sha(early + ".dpkg-dist") == new_tree["/etc/default/earlyoom"]["sha256"])
        dists = sorted(os.path.relpath(os.path.join(b, f), root) for b, _d, fs in os.walk(root)
                       for f in fs if f.endswith(".dpkg-dist"))
        check("%s: no other .dpkg-dist" % version, dists == ["etc/default/earlyoom.dpkg-dist"], dists)
        if version == "5.1":
            check("5.1: an /etc file the owner deleted stays deleted", not os.path.lexists(root + deleted))
        else:
            check("5.0: an /etc file new since 5.0 is installed", sha(root + deleted) == new_tree[deleted]["sha256"])
        for p in ("/etc/systemd/system/ollama.service", "/etc/apt/apt.conf.d/81zeta-update-check",
                  "/etc/udev/rules.d/80-zeta-events.rules"):
            check("%s: %s is the new one" % (version, p), sha(root + p) == new_tree[p]["sha256"])
        sudo = root + "/etc/sudoers.d/zeta-disk-encryption"
        check("%s: new sudoers file 0440" % version, os.path.isfile(sudo) and os.stat(sudo).st_mode & 0o777 == 0o440)
        left = [p for p in removed if os.path.lexists(root + p)]
        check("%s: nothing 6.0 dropped is left" % version, not left, left[:5])
        check("%s: files only %s shipped never appear" % (version, version), not [p for p in gone if os.path.lexists(root + p)])
        check("%s: version raised" % version, 'VERSION_ID="%s"' % V in open(root + "/etc/os-release").read()
              and "ZETA RAYS OS %s" % V in open(root + "/etc/issue").read()
              and open(root + "/usr/share/zeta/version").read().strip() == V)
        udev = any(p.startswith("/etc/udev/") and e.get("shipped", {}).get(version) != e["sha256"]
                   for p, e in manifest["files"].items())
        check("%s: udev reloaded only for rules changed since %s" % (version, version),
              ("udevadm control --reload" in out) == udev, out[-800:])
        check("%s: Ollama follows its changed unit" % version, "try-restart ollama.service" in out, out[-800:])
        check("%s: retired packages removed after apt (one-off unit)" % version,
              "systemd-run --no-block --quiet --collect --unit zeta-rays-retire" in out and
              out.rstrip().find("retire %s" % version) > 0)
        started = "systemctl start zeta-alarm-wake.path" in out
        check("%s: a new path unit starts now only where it is new" % version, started == (version == "5.0"), out[-600:])
        r = subprocess.run([sys.executable, "-I", "-B", root + D.DESKTOP_DIR + "/deb_apply.py", "retire", version,
                            "--root", root], capture_output=True, text=True)
        check("%s: the retire step runs (test mode: apt only printed)" % version, r.returncode == 0, r.stderr[-600:])
        before = {p: sha(root + p) for p in tree}
        r = script(post, root, "configure", V)
        out = r.stdout + r.stderr
        check("%s: a second postinst installs nothing" % version, r.returncode == 0 and "0 files installed" in out, out[-600:])
        check("%s: and changes no file" % version, before == {p: sha(root + p) for p in tree})
        dists2 = sorted(os.path.relpath(os.path.join(b, f), root) for b, _d, fs in os.walk(root)
                        for f in fs if f.endswith(".dpkg-dist"))
        check("%s: still one .dpkg-dist" % version, dists2 == dists, dists2)
finally:
    shutil.rmtree(TMP, ignore_errors=True)
    shutil.rmtree(FAKE_BIN, ignore_errors=True)

print("\nall passed" if not failed else "\n%d FAILED" % failed)
sys.exit(1 if failed else 0)
