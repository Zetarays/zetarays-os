#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""VM-F (20 Dec), installed 6.0 arm64 in VirtualBox: granite4.2:3b answered
an Italian question about leap years with "[Today: Sunday 20 December
2026.]" and then the answer: ZETA's own note copied at the START of the
answer. context.strip_note_echo removed it only at the end, so the copy
stayed in the conversation history (and the model reads it back). It is now
removed at the start too; "[1]" citation markers stay. The Italian texts
are in data/vmf_cases.json.

    python3 tools/tests/test_vmf_fixes.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.realpath(os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot", "usr", "lib", "zeta"))
sys.path.insert(0, LIB)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(LIB, "..", "..", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
    os.environ.pop(name, None)

from intelligence import context  # noqa: E402

with open(os.path.join(HERE, "data", "vmf_cases.json"), encoding="utf-8") as f:
    CASES = json.load(f)

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("ok   " + name)
    else:
        failed += 1
        print("FAIL " + name + ("  " + repr(detail) if detail else ""))


strip = context.strip_note_echo
seen = "[Today: Sunday 20 December 2026.]  \n" + CASES["leap_answer"]
check("a note copied at the start is removed", strip(seen) == CASES["leap_answer"], strip(seen))
check("a note copied at the end is still removed", strip("Sure. [Today: Sunday 20 December 2026.]") == "Sure.")
check("both copies are removed",
      strip("[Reply in Italian.] %s [Today: Sunday 20 December 2026.]" % CASES["greeting"]) == CASES["greeting"])
check("a note of today's date from short_date is removed",
      strip("[" + context.short_date() + "] Yes.") == "Yes.", strip("[" + context.short_date() + "] Yes."))
cited = "[1] The capital of Australia is Canberra."
check("a citation marker at the start stays", strip(cited) == cited, strip(cited))
check("brackets of the user's own topic stay", strip("[draft] notes") == "[draft] notes")
check("an answer that is only a note becomes empty", strip("[Today: Monday 1 June 2026.]") == "")
check("text without a note is unchanged", strip(CASES["days"]) == CASES["days"])
check("the voice still skips a piece that is only a note",
      context.NOTE_ECHO.fullmatch("[Today: Sunday 20 December 2026.]") is not None)

# --- zeta-verify-boot: the EFI/BOOT fallback gets the grub.cfg it looks for ------
# QEMU amd64, Calamares Erase (UEFI): EFI/BOOT/bootx64.efi is a copy of
# EFI/zetarays/grubx64.efi (Debian's signed GRUB). Started by the firmware as
# the fallback it found no grub.cfg next to itself and stopped at "grub>".
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402

SCRIPT = os.path.join(LIB, "..", "..", "local", "libexec", "zeta-verify-boot")
STUB = "search.fs_uuid 0000 root\nset prefix=($root)'/grub'\nconfigfile $prefix/grub.cfg\n"


def esp(fallback_same=True, stub=True, boot_dir="BOOT", name="bootx64.efi"):
    root = tempfile.mkdtemp(prefix="zeta-vmf-esp-")
    ours = os.path.join(root, "EFI", "zetarays")
    os.makedirs(ours)
    os.makedirs(os.path.join(root, "EFI", boot_dir))
    with open(os.path.join(ours, "grubx64.efi"), "wb") as f:
        f.write(b"GRUB-SIGNED")
    if stub:
        with open(os.path.join(ours, "grub.cfg"), "w") as f:
            f.write(STUB)
    with open(os.path.join(root, "EFI", boot_dir, name), "wb") as f:
        f.write(b"GRUB-SIGNED" if fallback_same else b"SOMEONE-ELSES")
    return root


def run_verify(root):
    # the rest of the script checks the real /boot: its exit code is not looked at
    subprocess.run(["bash", SCRIPT], env=dict(os.environ, ZETA_ESP=root),
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)


d = esp()
run_verify(d)
got = os.path.join(d, "EFI", "BOOT", "grub.cfg")
check("our fallback gets the grub.cfg of EFI/zetarays",
      os.path.isfile(got) and open(got).read() == STUB)
shutil.rmtree(d)
d = esp(fallback_same=False)
run_verify(d)
check("someone else's fallback is left alone", not os.path.exists(os.path.join(d, "EFI", "BOOT", "grub.cfg")))
shutil.rmtree(d)
d = esp(stub=False)
run_verify(d)
check("no grub.cfg in EFI/zetarays: nothing copied", not os.path.exists(os.path.join(d, "EFI", "BOOT", "grub.cfg")))
shutil.rmtree(d)
d = esp(name="BOOTX64.EFI")
run_verify(d)
check("an upper-case BOOTX64.EFI is recognised", os.path.isfile(os.path.join(d, "EFI", "BOOT", "grub.cfg")))
shutil.rmtree(d)
text = open(SCRIPT, encoding="utf-8").read()
check("the copy runs before the checks that can fail",
      0 <= text.find("\nfallback_config\n") < text.find("MODULES=\"\""))

# --- mako: critical notifications show all their text ------------------------
# qemuarm 2560x1600 scale 2: the update notice was cut in the middle of its
# last sentence (mako's default height is 100 px); what to click was not readable.
import re  # noqa: E402

CHROOT = os.path.join(LIB, "..", "..", "..")


def section(text, header):
    m = re.search(r"^" + re.escape(header) + r"\n((?:[^\[\n].*\n|#.*\n|\n)*)", text, re.M)
    return m.group(1) if m else ""


skel = open(os.path.join(CHROOT, "etc", "skel", ".config", "mako", "config"), encoding="utf-8").read()
crit = section(skel, "[urgency=critical]")
check("skel: critical section keeps no timeout and gets height=200",
      "default-timeout=0" in crit and "height=200" in crit, crit)
app = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-appearance"), encoding="utf-8").read()
tmpl = app[app.index('conf_text = """'):]
check("zeta-appearance writes the critical section (no timeout, height=200) before the modes",
      0 <= tmpl.find("[urgency=critical]\ndefault-timeout=0\nheight=200") < tmpl.find("[mode=do-not-disturb]"))
sess = open(os.path.join(CHROOT, "usr", "local", "bin", "zeta-session"), encoding="utf-8").read()
m = re.search(r'^mako_conf=.*?^fi$', sess, re.M | re.S)
snippet = m.group(0) if m else ""


def session_fix(before):
    home = tempfile.mkdtemp(prefix="zeta-vmf-home-")
    os.makedirs(os.path.join(home, ".config", "mako"))
    conf = os.path.join(home, ".config", "mako", "config")
    with open(conf, "w") as f:
        f.write(before)
    subprocess.run(["bash", "-c", snippet], env=dict(os.environ, HOME=home), timeout=20)
    after = open(conf).read()
    shutil.rmtree(home)
    return after


old6 = "width=360\n\n[urgency=critical]\ndefault-timeout=0\n"
check("zeta-session: a 6.0 config without height gets it", "height=200" in session_fix(old6))
old51 = "width=360\nmax-history=50\n"
out = session_fix(old51)
check("zeta-session: a 5.1 config gets the whole section", "[urgency=critical]\ndefault-timeout=0\nheight=200" in out)
check("zeta-session: a fixed config is left as it is", session_fix(out) == out)

print("\n%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
