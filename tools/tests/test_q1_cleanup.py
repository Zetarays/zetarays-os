#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the 6.0 cleanup Q1 (no visible change): the shared helpers that
replaced the copies of text folding, JSON files and notifications.

  - text.fold (Search, Photos) and state.norm_request (ZETA's requests):
    byte-identical to the copies they replaced, over all of Unicode;
  - system.load_json / save_json / write_if_changed: the contract the
    converted load/save pairs rely on;
  - system.notify / notify_command with app= and wait=seconds: the same
    notify-send command the copies built by hand;
  - i18n.and_list: the list in words of resume and routines;
  - the media-server list of reinstall.py equals the upgrade's one.

No notification daemon: subprocess is faked.

    python3 tools/tests/test_q1_cleanup.py
"""
import ast
import json
import os
import stat
import sys
import tempfile
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
CHROOT = os.path.join(ROOT, "live-build", "config", "includes.chroot")
ZETA = os.path.join(CHROOT, "usr", "lib", "zeta")
sys.path.insert(0, ZETA)
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
for name in ("LANGUAGE", "LC_ALL", "LC_MESSAGES"):
    os.environ.pop(name, None)
os.environ["LANG"] = "C"
TMP = tempfile.mkdtemp(prefix="zeta-q1-")
os.environ["HOME"] = TMP
os.environ["XDG_RUNTIME_DIR"] = TMP

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


# ================================================================ text folding
import text  # noqa: E402
from search import answers, natural  # noqa: E402
from system import photos  # noqa: E402
from intelligence.agent import state as S  # noqa: E402
from intelligence import repair  # noqa: E402


def old_search_fold(t):                       # natural.fold, photos.fold
    t = unicodedata.normalize("NFKD", str(t or "").casefold().replace("’", "'"))
    return "".join(c for c in t if not unicodedata.combining(c))


def old_answers_fold(t):
    t = unicodedata.normalize("NFKD", str(t or "").casefold().replace("’", "'"))
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


def old_plain(t):                             # state.fold
    t = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def old_request(t, marks=" .,:;!?"):         # cap_inbox, cap_terminal, cap_summary, cap_knowledge, sources
    return " ".join(old_plain(str(t or "").replace("’", "'")).split()).strip(marks)


samples = ["", None, "Zürich", "Café D’Été", "ß ﬁ Ⅻ ² Å", "  tab\there\nnbsp ", "L’ÉTÉ dell’anno!",
           "¿Qué? ¡Sí!", "...?!"]
for start in range(0, 0x30000, 512):
    chunk = "".join(chr(c) for c in range(start, start + 512) if not 0xD800 <= c <= 0xDFFF)
    samples += [chunk, " ’ ".join(chunk[i:i + 7] for i in range(0, len(chunk), 7)) + " .!"]
check("text.fold: natural and photos use it", natural.fold is text.fold and photos.fold is text.fold)
bad = [repr(t)[:40] for t in samples if text.fold(t) != old_search_fold(t)
       or answers.fold(t) != old_answers_fold(t)]
check("text.fold, answers.fold: byte-identical to the copies (%d texts)" % len(samples), not bad, bad[:3])
bad = [repr(t)[:40] for t in samples if S.norm_request(t) != old_request(t)
       or repair.norm(t) != old_request(t, " .,:;!?¿¡")]
check("state.norm_request, repair.norm: byte-identical to the copies", not bad, bad[:3])
check("text.fold: casefold and compatibility forms", text.fold("Straße ﬁle D’Été") == "strasse file d'ete")
check("norm_request: apostrophe, spaces, marks", S.norm_request("  Zürich’s   Café?! ") == "zurich's cafe")

# ================================================================ JSON files
import system  # noqa: E402


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


p = os.path.join(TMP, "j", "a.json")
check("load_json: missing file -> default", system.load_json(p, {"d": 1}) == {"d": 1})
check("load_json: missing file, no default -> None", system.load_json(p) is None)
write(p, b"{broken")
check("load_json: broken -> default", system.load_json(p, []) == [])
write(p, b"\xff\xfe")
check("load_json: not UTF-8 -> default", system.load_json(p, {}) == {})
write(p, b"[1, 2]")
check("load_json: another type -> default", system.load_json(p, {}) == {})
check("load_json: no default -> any value", system.load_json(p) == [1, 2])
write(p, b'{"a": "\xc3\xbc"}')
check("load_json: the value", system.load_json(p, {}) == {"a": "ü"})
os.chmod(p, 0)
if os.geteuid() != 0:
    check("load_json: unreadable -> default", system.load_json(p, {"x": 0}) == {"x": 0})
os.chmod(p, 0o644)

q = os.path.join(TMP, "s", "deep", "b.json")
system.save_json(q, {"b": "ü", "a": [1]}, 0o600, folder_mode=0o700, indent=1, ensure_ascii=False)
check("save_json: the same text as json.dump",
      open(q, encoding="utf-8").read() == json.dumps({"b": "ü", "a": [1]}, indent=1, ensure_ascii=False))
check("save_json: permissions", stat.S_IMODE(os.stat(q).st_mode) == 0o600)
check("save_json: folder mode", stat.S_IMODE(os.stat(os.path.dirname(q)).st_mode) & 0o077 == 0)
check("save_json: no temporary file left", os.listdir(os.path.dirname(q)) == ["b.json"])
try:
    system.save_json(q, {"x": object()})
    raised = False
except TypeError:
    raised = True
check("save_json: data that is not JSON raises, the file stays", raised and system.load_json(q, {})["b"] == "ü")

w = os.path.join(TMP, "w", "f.ics")
check("write_if_changed: new file", system.write_if_changed(w, "A\r\nB\r\n", 0o600, 0o700, "") is True)
check("write_if_changed: same text, not written",
      system.write_if_changed(w, "A\r\nB\r\n", 0o600, 0o700, "") is False)
check("write_if_changed: newline='' keeps CRLF", open(w, "rb").read() == b"A\r\nB\r\n")
check("write_if_changed: permissions", stat.S_IMODE(os.stat(w).st_mode) == 0o600)
check("write_if_changed: changed text", system.write_if_changed(w, "C\n") is True and open(w).read() == "C\n")

# ================================================================ notifications
ran, spawned = [], []
real_run, real_spawn = system.subprocess.run, system.spawn
system.subprocess.run = lambda cmd, **kw: ran.append((cmd, kw))
system.spawn = lambda cmd: spawned.append(cmd) or True
try:
    from intelligence import rules  # noqa: E402
    rules.notify("Rule", "a <b>")
    check("rules.notify: the command of 5.1", ran[-1][0] == ["notify-send", "-a", "ZETA", "-i", "zeta-ai", "-u", "low",
                                                           "-t", "8000", "Rule", "a &lt;b&gt;"]
          and ran[-1][1]["timeout"] == 5)
    repair._notify("Stopped", "x")
    check("repair._notify: the command of 5.1",
          ran[-1][0] == ["notify-send", "-a", "ZETA", "-i", "dialog-warning", "Stopped", "x"])
    system.notify("T", "B", "zeta-clock", urgency="critical", wait=10, app="ZETA")
    check("notify: wait=seconds", ran[-1][1]["timeout"] == 10 and ran[-1][0][:3] == ["notify-send", "-a", "ZETA"])
    system.notify("Dock", "text", "zeta-dock", app="Dock")
    check("notify: app, not waited for",
          spawned[-1] == ["notify-send", "-a", "Dock", "-i", "zeta-dock", "Dock", "text"])
    check("notify: default app unchanged", system.notify_command("x")[:3] == ["notify-send", "-a", "ZETA RAYS"])
finally:
    system.subprocess.run, system.spawn = real_run, real_spawn

# ================================================================ lists in words
from i18n import and_list  # noqa: E402

check("and_list", [and_list(n) for n in ([], [""], ["A"], ["A", "", "B"], ["A", "B", "C"])]
      == ["", "", "A", "A and B", "A, B and C"])


# ================================================================ media servers: one list
def tuple_of(path, name):
    for node in ast.parse(open(path, encoding="utf-8").read()).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            return ast.literal_eval(node.value)
    return None


upgrade = tuple_of(os.path.join(ROOT, "tools", "upgrade", "zeta_upgrade.py"), "PROTECTED_SYSTEM")
reinstall = tuple_of(os.path.join(ZETA, "system", "reinstall.py"), "PROTECTED_SYSTEM")
check("PROTECTED_SYSTEM: reinstall.py and the upgrade keep the same list", upgrade and upgrade == reinstall)

import shutil  # noqa: E402

shutil.rmtree(TMP, ignore_errors=True)
print("test_q1_cleanup: %d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
