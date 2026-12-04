#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for usr/lib/zeta/system/notifications.py (per-app rules, mako
sections, saved history, grouping) and usr/lib/zeta/search/keywords.py
(the keyword table shared by zeta-search and the Settings search).

    python3 tools/tests/test_notifications.py
"""
import json
import os
import stat
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot",
                                "usr", "lib", "zeta"))
from system import notifications as N  # noqa: E402
from search import keywords as K  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


# --- app names and rules
check("plain name kept", N.clean_app_name("  Firefox ") == "Firefox")
check("spaces allowed", N.clean_app_name("Google Chrome") == "Google Chrome")
check("quote refused", N.clean_app_name('a"b') == "")
check("backslash refused", N.clean_app_name("a\\b") == "")
check("newline refused", N.clean_app_name("a\nb") == "")
check("empty refused", N.clean_app_name("   ") == "")
check("not a string refused", N.clean_app_name(None) == "")
check("too long refused", N.clean_app_name("x" * 200) == "")

r = N.clean_rules({"Firefox": "mute", "Mail": "show", "Ba\nd": "mute", "X": "loud", 3: "mute"})
check("clean rules", r == {"Firefox": "mute"}, r)
check("rules not a dict", N.clean_rules(["a"]) == {})
r = N.set_rule({"A": "mute"}, "B", "history")
check("set rule adds", r == {"A": "mute", "B": "history"}, r)
r = N.set_rule(r, "A", "show")
check("show removes the rule", r == {"B": "history"}, r)
check("unknown mode ignored", N.set_rule({"A": "mute"}, "A", "loud") == {"A": "mute"})

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "sub", "rules.json")
    N.save_rules({"Thunderbird": "silent", "Bad\"": "mute"}, path)
    check("rules saved and loaded", N.load_rules(path) == {"Thunderbird": "silent"})
    with open(path, "w") as f:
        f.write("{broken")
    check("broken rules file = no rules", N.load_rules(path) == {})
    check("missing rules file = no rules", N.load_rules(os.path.join(tmp, "none.json")) == {})

# --- mako sections
check("no rules, no sections", N.mako_rules({}, 5000) == "")
text = N.mako_rules({"Firefox": "mute", "Chat App": "history", "Mail": "silent"}, 7000)
lines = text.splitlines()
check("quoted criteria", '[app-name="Chat App"]' in lines, text)
check("mute has no history", "history=0" in text.split('[app-name="Firefox"]')[1].split("[")[0], text)
check("history keeps history", "history=0" not in text.split('[app-name="Chat App"]')[1].split("[")[0])
check("hidden ones expire at once", text.count("ignore-timeout=1") == 2 and text.count("default-timeout=1\n") == 2)
check("silent only drops the sound",
      text.split('[app-name="Mail"]')[1].strip().splitlines() == ["on-notify=none"], text)
check("critical restored for hidden modes",
      '[app-name="Firefox" urgency=critical]' in lines and '[app-name="Chat App" urgency=critical]' in lines
      and '[app-name="Mail" urgency=critical]' not in lines, text)
check("critical gets the normal duration", "default-timeout=7000" in text)
check("invalid rule not written", N.mako_rules({'Evil"]\n[x': "mute"}, 5000) == "")
check("sections sorted", text.index("Chat App") < text.index("Firefox") < text.index("Mail"))
check("sound command quoted", N.sound_command("/a b/c.oga") == "exec pw-play '/a b/c.oga'")


# --- saved history
def note(i, app="Mail", summary="s", body="b"):
    return {"id": i, "app-name": app, "summary": summary, "body": body}


check("plain strips markup", N.plain("<b>Hi</b> &amp; you") == "Hi & you")
check("plain non string", N.plain(5) == "")
check("key from pid and id", N.entry_key(note(4), 99) == "99:4")
check("key without pid is a digest", N.entry_key(note(4), 0).startswith("h:"))
check("digest stable", N.entry_key(note(4), 0) == N.entry_key(note(4), 0))

h = N.merge_history([], [note(1), note(3, "Chat"), note(2)], 10, 1000)
check("merge newest first", [e["key"] for e in h] == ["10:3", "10:2", "10:1"], h)
check("entry fields", h[0] == {"key": "10:3", "app": "Chat", "summary": "s", "body": "b", "time": 1000}, h[0])
h2 = N.merge_history(h, [note(1), note(2), note(3, "Chat"), note(4)], 10, 2000)
check("only new ones added, old times kept",
      [e["key"] for e in h2] == ["10:4", "10:3", "10:2", "10:1"] and h2[1]["time"] == 1000, h2)
# mako restarted: ids from 1 again, new pid
h3 = N.merge_history(h2, [note(1, "Files")], 11, 3000)
check("restart keeps the old history", [e["key"] for e in h3] == ["11:1", "10:4", "10:3", "10:2", "10:1"])
many = N.merge_history([], [note(i) for i in range(1, 80)], 5, 0)
check("limit 50", len(many) == 50 and many[0]["key"] == "5:79" and many[-1]["key"] == "5:30")
check("markup stripped in saved text",
      N.merge_history([], [note(1, summary="<i>x</i>")], 1, 0)[0]["summary"] == "x")

bad = [{"key": "a", "app": 3, "summary": None, "time": "x"}, "junk", {"no": "key"},
       {"key": "a", "app": "dup"}]
c = N.clean_history(bad)
check("clean history", c == [{"key": "a", "app": "", "summary": "", "body": "", "time": 0}], c)
check("history not a list", N.clean_history({"a": 1}) == [])

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "zeta", "notifications.json")
    N.save_history(h3, path)
    check("history saved and loaded", N.load_history(path) == h3)
    check("history file private", stat.S_IMODE(os.stat(path).st_mode) == 0o600,
          oct(os.stat(path).st_mode))
    check("saved file is JSON", isinstance(json.load(open(path)), list))
    with open(path, "w") as f:
        f.write("[{")
    check("broken history = empty", N.load_history(path) == [])
    os.environ["XDG_STATE_HOME"] = tmp
    check("history path follows XDG_STATE_HOME", N.history_path() == path)

# --- grouping
g = N.group_by_app(N.merge_history([], [note(1, "A"), note(2, "B"), note(3, "A"), note(4, "")], 1, 0))
check("groups in order of newest", [a for a, _ in g] == ["", "A", "B"], g)
check("group counts", [len(es) for _, es in g] == [1, 2, 1])
check("known apps", N.known_apps(h3, {"Zed": "mute"}) == ["Chat", "Files", "Mail", "Zed"])

# --- shared keywords (zeta-search and Settings)
check("fold accents", K.fold("Café Ü") == "cafe u")
check("empty query matches", K.matches("  ", "anything"))
check("title match", K.matches("wi", "Wi-Fi & Network"))
check("keyword match", K.matches("internet", "Wi-Fi & Network", K.page_words("network")))
check("every word must match", not K.matches("wifi printer", "Wi-Fi & Network", K.page_words("network")))
check("accent-insensitive query", K.matches("cafe", "Café"))
check("power keywords", K.matches("shutdown", K.page_words("power")))
check("page without keywords", K.page_words("printers") == "")
check("sound page uses the sound entry", "volume" in K.page_words("audio"))
check("same table as zeta-search", K.KEYWORDS["dock"] == K.page_words("dock"))
check("every mapped entry exists", all(v in K.KEYWORDS for v in K.PAGE_KEYWORDS.values()))

print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
