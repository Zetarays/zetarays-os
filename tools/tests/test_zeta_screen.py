#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The ZETA screen of 5.0 (core/screen.py, core/opened.py): what is shown
when, without GTK. With python3-gi installed (in the system or a test
container) the ZETA mode markup is checked too.

    python3 tools/tests/test_zeta_screen.py
"""
import os
import sys
import types
from collections import namedtuple

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CHROOT = os.path.join(ROOT, "live-build/config/includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr/lib/zeta"))

from core import opened, screen  # noqa: E402

failed = 0
checks = 0


def check(name, ok, detail=""):
    global failed, checks
    checks += 1
    print("%s %s%s" % ("OK  " if ok else "FAIL", name, (" (%s)" % (detail,)) if detail and not ok else ""))
    failed += 0 if ok else 1


# ----------------------------------------------------------------- states
for conv, want in (("idle", "idle"), ("listening", "listening"), ("thinking", "processing"),
                   ("speaking", "replying"), ("stopped", "idle"), ("", "idle"), (None, "idle")):
    check("conversation %r -> pyramid %r" % (conv, want), screen.presence_state(conv) == want)
for rec, want in (("idle", "listening"), ("listening", "listening"), ("processing", "processing"),
                  ("other", "idle")):
    check("microphone button %r -> pyramid %r" % (rec, want), screen.recognizer_state(rec) == want)
check("every pyramid state is one presence.py knows",
      set(screen._CONVERSATION.values()) | set(screen._RECOGNIZER.values()) <= set(screen.PRESENCE_STATES))
texts = {st: screen.status_text(st) for st in screen.PRESENCE_STATES}
check("a different line under ZETA for each state", len(set(texts.values())) == 4, texts)
check("listening says so", texts["listening"] == "I'm listening")
check("an unknown state reads as rest", screen.status_text("nonsense") == texts["idle"])

# ------------------------------------------------------------------ chips
text, kind = screen.network_chip(None)
check("network chip at rest: local, no internet", kind == "local" and "no internet" in text)
text, kind = screen.network_chip("wikipedia.org")
check("network chip online names the site", kind == "online" and text.endswith("wikipedia.org"))
check("a blank site is not online", screen.network_chip("  ")[1] == "local")
check("the compact chip is shorter", len(screen.network_chip_short(None)[0]) < len(screen.network_chip(None)[0]))
check("the compact chip names the site too", screen.network_chip_short("example.org")[1] == "online")
# the answer on screen came from a site: the chip names it until the next question
text, kind = screen.network_chip(None, "wikidata.org")
check("after a lookup the chip stays online", kind == "online" and "wikidata.org" in text, text)
text, kind = screen.network_chip_short(None, "wikidata.org")
check("the compact chip names the site used", kind == "online" and "wikidata.org" in text, text)
check("a lookup running wins over the site used",
      "example.org" in screen.network_chip("example.org", "wikidata.org")[0])
check("no site used: local again", screen.network_chip(None, None)[1] == "local")
check("a quick lookup stays visible a moment", 0.5 <= screen.NETWORK_HOLD <= 3)

MIC = [  # talking, state, duplex, recording -> on
    (False, "idle", False, False, False),
    (False, "idle", False, True, True),          # the microphone button records
    (True, "listening", False, False, True),
    (True, "thinking", False, False, False),     # the microphone is closed while she thinks
    (True, "speaking", False, False, False),     # half duplex: closed while she speaks
    (True, "speaking", True, False, True),       # echo canceller: open while she speaks
    (True, "thinking", True, False, False),
    (False, "listening", True, False, False),    # a conversation that already ended
]
for talking, state, duplex, rec, want in MIC:
    check("microphone chip: talking=%s %s duplex=%s recording=%s -> %s" % (talking, state, duplex, rec, want),
          screen.mic_on(talking, state, duplex, rec) is want)

# ------------------------------------------------------------------- text
check("short text stays", screen.clip("open the  documents", 40) == "open the documents")
long = "please open the quote I was writing yesterday and turn the music down a little bit more"
c = screen.clip(long, 40)
check("long text is cut at a word, with an ellipsis", len(c) <= 40 and c.endswith("…") and " " in c and not c[:-1].endswith(" "), c)
check("the pill quotes the sentence", screen.you_said("open documents") == "You: “open documents”")
check("no sentence, no pill", screen.you_said("   ") == "")
check("the pill is one line", "\n" not in screen.you_said("one\ntwo"))
check("a short answer is large", screen.answer_size("Done. Two prices are still missing on page 2.") == "large")
check("a paragraph is medium", screen.answer_size("x" * 300) == "medium")
check("a long answer is small", screen.answer_size("x" * 1000) == "small")
check("an empty answer is large (hidden anyway)", screen.answer_size("") == "large")

# ----------------------------------------------------------------- layout
for (w, h), cols in (((1920, 1080), True), ((2560, 1440), True), ((1600, 900), True),
                     ((1366, 768), True), ((1280, 800), False), ((1024, 768), False), ((800, 600), False)):
    lay = screen.layout(w, h)
    check("%dx%d: side columns %s" % (w, h, "shown" if cols else "hidden"), lay.columns is cols, lay)
    if lay.columns:
        free = w - 2 * (lay.column_width + screen.SIDE_MARGIN)
        check("%dx%d: the middle stays free for the answer (%d px)" % (w, h, free), free >= screen.CENTER_MIN)
    check("%dx%d: the pyramid takes at most half the height" % (w, h), 160 <= lay.pyramid_height <= h * 0.5)
check("1024x768 is compact", screen.layout(1024, 768).compact)
check("1920x1080 is not compact", not screen.layout(1920, 1080).compact)
check("large screens get wide columns", screen.layout(1920, 1080).column_width == screen.COLUMN_WIDTH)
check("a column with nothing in it is hidden", not screen.side_visible(True, False))
check("a column that does not fit is hidden", not screen.side_visible(False, True))
check("a column that fits and has items is shown", screen.side_visible(True, True))

# ------------------------------------------------------ journal: absent
real = sys.modules.get("intelligence.agent.journal")
sys.modules["intelligence.agent.journal"] = None      # import of it fails, as when it is not installed
check("no journal module: journal() is None", screen.journal() is None)
check("no journal module: the list is empty", screen.actions_since(0) == [])
ok, msg = screen.undo("x")
check("no journal module: undo says why, no crash", ok is False and msg)
if real is None:
    del sys.modules["intelligence.agent.journal"]
else:
    sys.modules["intelligence.agent.journal"] = real

# ------------------------------------------------------ journal: present
Entry = namedtuple("Entry", "id time title ok undo_label")
Outcome = namedtuple("Outcome", "ok message")


class FakeJournal:
    def __init__(self, entries, strict=False, broken=False):
        self.entries, self.strict, self.broken = entries, strict, broken
        self.asked = None
        self.undone = []

    def recent(self, limit=8, since=None, **kw):
        if self.broken:
            raise OSError("disk")
        self.asked = (limit, since)
        out = [e for e in self.entries if since is None or (isinstance(e.time, (int, float)) and e.time >= since)]
        return sorted(out, key=lambda e: e.time if isinstance(e.time, (int, float)) else 0, reverse=True)[:limit]

    def undo(self, entry_id):
        self.undone.append(entry_id)
        if entry_id == "boom":
            raise RuntimeError("it broke")
        return Outcome(entry_id != "gone", "I moved it back." if entry_id != "gone" else "It is no longer there.")


class NoSince(FakeJournal):
    def recent(self, limit=8):                     # an older signature: filtered here
        return list(reversed(self.entries))[:limit]


T = 1_796_700_000.0               # 8 Dec 2026, 03:20 UTC
J = FakeJournal([
    Entry("a", T - 100, "Music at 30%", True, "Volume back to 70%"),
    Entry("b", T + 10, "Opened Quote.pdf", True, None),
    Entry("c", T + 20, "Moved notes.txt to Documents", True, "Move it back"),
    Entry("d", T + 30, "Couldn't rename the folder", False, None),
    Entry("e", T + 40, "", True, None),
])
rows = screen.actions_since(T, module=J)
check("the journal is asked for 8 since the session began", J.asked == (8, T))
check("only this session's actions, newest first, blank titles skipped",
      [r.id for r in rows] == ["d", "c", "b"], [r.id for r in rows])
check("an undoable action has Undo", rows[1].can_undo and rows[1].undo_label == "Move it back")
check("an action that cannot be undone has none", not rows[2].can_undo)
check("a failed action is marked", rows[0].ok is False)
rows = screen.actions_since(T, limit=2, module=J)
check("the limit is passed on and respected", J.asked == (2, T) and len(rows) <= 2)
old = NoSince([Entry("x", T - 5, "Before", True, None),
               Entry("y", "2026-12-08T10:00:00", "ISO time", True, "Undo it"),
               Entry("z", T + 5, "After", True, None)])
rows = screen.actions_since(T, module=old)
check("a journal without `since`: filtered here (numbers and ISO times), newest first",
      [r.id for r in rows] == ["y", "z"], [r.id for r in rows])
check("ISO times are understood", screen._epoch("2026-12-08T10:00:00+00:00") == 1796724000.0
      and screen._epoch("2026-12-08T10:00:00Z") == 1796724000.0)
check("a datetime is understood", screen._epoch(__import__("datetime").datetime.fromtimestamp(T)) == T)
check("nonsense time is ignored", screen._epoch("yesterday") is None and screen._epoch(None) is None)
check("a broken journal gives an empty list", screen.actions_since(T, module=FakeJournal([], broken=True)) == [])
check("a long title is cut", len(screen.actions_since(0, module=FakeJournal([Entry("l", T, "x " * 80, True, None)]))[0].title) <= 70)
check("an entry without id cannot be undone",
      not screen.actions_since(0, module=FakeJournal([Entry(None, T, "t", True, "Undo")]))[0].can_undo)
check("undo passes the id and returns the message", screen.undo("c", module=J) == (True, "I moved it back.") and J.undone[-1] == "c")
check("undo refused: the reason is shown", screen.undo("gone", module=J) == (False, "It is no longer there."))
ok, msg = screen.undo("boom", module=J)
check("undo that raises: no crash, the error is said", ok is False and "it broke" in msg)

# --------------------------------------- journal: the real one of task W2-E
try:
    from intelligence.agent import journal as real_journal
except Exception as e:  # noqa: BLE001 - not merged yet, or its imports need the system
    print("SKIP the real journal (%s)" % e)
else:
    import json
    import tempfile
    tmp = tempfile.mkdtemp(prefix="zeta-screen-test-")
    saved_path = real_journal.PATH
    real_journal.PATH = os.path.join(tmp, "journal.jsonl")
    try:
        with open(real_journal.PATH, "w", encoding="utf-8") as f:
            for r in ({"id": "old", "time": T - 50, "capability": "set_volume", "title": "Volume at 20%",
                       "ok": True, "undo": {"capability": "set_volume", "arguments": {"level": 50}}},
                      {"id": "v1", "time": T + 1, "capability": "set_volume", "title": "Volume at 30%",
                       "ok": True, "undo": {"capability": "set_volume", "arguments": {"level": 70}}},
                      {"id": "m1", "time": T + 2, "capability": "move_item", "title": "Moved a.txt",
                       "ok": True, "undo": {"capability": "move_item", "arguments": {}}},
                      {"id": "m1", "mark": "undone", "time": T + 3},
                      {"id": "f1", "time": T + 4, "capability": "rename_item", "title": "Not renamed",
                       "ok": False, "undo": None}):
                f.write(json.dumps(r) + "\n")
            f.write("{half a line\n")
        rows = screen.actions_since(T, module=real_journal)
        check("real journal: this session only, newest first", [r.id for r in rows] == ["f1", "m1", "v1"],
              [r.id for r in rows])
        check("real journal: an undoable action has Undo", rows[2].can_undo)
        check("real journal: an undone one has no Undo any more", not rows[1].can_undo)
        check("real journal: a failed one is marked and has no Undo", not rows[0].ok and not rows[0].can_undo)
    finally:
        real_journal.PATH = saved_path

# -------------------------------------------------------- what ZETA opened
HOME = "/home/ada"
check("a file in a folder of home", screen.place_of("/home/ada/Documents/Quote.pdf", HOME) == "~/Documents")
check("a file in home itself", screen.place_of("/home/ada/notes.txt", HOME) == "~")
check("a file outside home", screen.place_of("/media/ada/USB/a.txt", HOME) == "/media/ada/USB")
check("a home-like prefix is not home", screen.place_of("/home/adam/x.txt", HOME) == "/home/adam")

it = opened.from_command(["xdg-open", "https://www.example.org/news?id=3"], HOME, now=5)
check("a page: its site", it.kind == "page" and it.name == "example.org" and it.place == "www.example.org", it)
it = opened.from_command(["xdg-open", "/home/ada/Documents/Quote.pdf"], HOME, now=5)
check("a file: its name and place", it.kind == "file" and it.name == "Quote.pdf" and it.place == "~/Documents", it)
it = opened.from_command(["zeta-default-app", "file", "/home/ada/Music"], HOME, now=5)
check("a folder from the file manager", it.kind == "folder" and it.name == "Music" and it.place == "~", it)
it = opened.from_command(["zeta-default-app", "file", "trash:///"], HOME, now=5)
check("the Trash", it.kind == "trash" and it.name == "Trash")
it = opened.from_command(["/usr/bin/xdg-open", "file:///home/ada/a%20b.txt"], HOME, now=5)
check("a file:// address", it is not None and it.kind == "file")
for argv in (["firefox"], ["xdg-open"], ["xdg-open", "notes.txt"], ["zeta-default-app", "browser", "x"],
             ["sh", "-c", "xdg-open /etc/passwd"], ["zeta-settings", "network"], [], None):
    check("not an opening: %r" % (argv,), opened.from_command(argv, HOME) is None)

check("show a file: its folder", opened.show_command(opened.Item("file", "/home/ada/Documents/Quote.pdf", "Quote.pdf", "~/Documents", 1))
      == ["zeta-default-app", "file", "/home/ada/Documents"])
check("show a folder: the folder", opened.show_command(opened.Item("folder", "/home/ada/Music", "Music", "~", 1))
      == ["zeta-default-app", "file", "/home/ada/Music"])
check("show a page: the page", opened.show_command(opened.Item("page", "https://example.org", "example.org", "", 1))
      == ["xdg-open", "https://example.org"])
check("nothing opened: no command", opened.show_command(None) is None)
labels = {k: opened.button_label(opened.Item(k, "/x", "x", "", 1)) for k in ("file", "folder", "page")}
check("a button label for each kind", len(set(labels.values())) == 3 and all(labels.values()), labels)
check("icons", opened.icon_name(opened.Item("page", "", "", "", 1)) == "web-browser-symbolic"
      and opened.icon_name(opened.Item("folder", "", "", "", 1)) == "folder-symbolic"
      and opened.icon_name(opened.Item("file", "", "", "", 1), "x-office-document-symbolic") == "x-office-document-symbolic"
      and opened.icon_name(opened.Item("file", "", "", "", 1)) == "text-x-generic-symbolic")

# the watch on the actions, with fake agent modules
fake_pkg = types.ModuleType("intelligence")
fake_pkg.__path__ = []
fake_agent_pkg = types.ModuleType("intelligence.agent")
fake_agent_pkg.__path__ = []
fake_state = types.ModuleType("intelligence.agent.state")
fake_agent = types.ModuleType("intelligence.agent.agent")
launched = []
fake_state.launch = lambda cmd, cwd=None, env=None: launched.append(cmd) or "process"
FakeOutcome = namedtuple("FakeOutcome", "ok message")


def fake_execute(name, args, confirm=None, origin="local", authorized=False):
    for cmd in args.get("cmds", []):
        fake_state.launch(cmd)
    return FakeOutcome(args.get("ok", True), "done")


fake_agent.execute = fake_execute
fake_pkg.agent = fake_agent_pkg
fake_agent_pkg.agent, fake_agent_pkg.state = fake_agent, fake_state
saved = {k: sys.modules.get(k) for k in ("intelligence", "intelligence.agent", "intelligence.agent.agent", "intelligence.agent.state")}
sys.modules.update({"intelligence": fake_pkg, "intelligence.agent": fake_agent_pkg,
                    "intelligence.agent.agent": fake_agent, "intelligence.agent.state": fake_state})
opened._installed, opened._last = False, None
try:
    check("install() watches the actions", opened.install() and opened.install())
    check("the launch still happens and returns the process", fake_state.launch(["true"]) == "process" and launched[-1] == ["true"])
    check("a launch outside an action is not 'opened'", opened.last() is None)
    home_doc = os.path.join(os.path.expanduser("~"), "Documents", "Quote.pdf")
    fake_agent.execute("open_file", {"cmds": [["xdg-open", home_doc]]})
    it = opened.last()
    check("an action that opened a file: it is the last opened", it is not None and it.target == home_doc and it.place == "~/Documents", it)
    fake_agent.execute("open_url", {"cmds": [["xdg-open", "https://example.org"]], "ok": False})
    check("an action that failed does not replace it", opened.last().target == home_doc)
    fake_agent.execute("open_application", {"cmds": [["firefox"]]})
    check("opening an app is not a file, folder or page", opened.last().target == home_doc)
    fake_agent.execute("two", {"cmds": [["zeta-default-app", "file", "/srv/a"], ["xdg-open", "https://example.org/b"]]})
    check("of two openings, the last one counts", opened.last().kind == "page")
    check("since: something opened before the session is not shown", opened.last(since=opened.last().time + 1) is None)
    check("the watch keeps the original functions", fake_agent.execute.__wrapped__ is fake_execute)
finally:
    for k, v in saved.items():
        if v is None:
            sys.modules.pop(k, None)
        else:
            sys.modules[k] = v
    opened._installed, opened._last = False, None

# ------------------------------------------ Replace (rewrite_text, task W2-D)
O = namedtuple("O", "ok message data")
opened._replaceable = 0.0
check("nothing rewritten: no Replace", not opened.replaceable(0))
opened.outcome_seen("rewrite_text", O(True, "Here it is", {"replaceable": True, "kind": "formal"}), now=100.0)
check("a rewritten text that can go back: Replace", opened.replaceable(50.0))
check("only for this turn", not opened.replaceable(150.0))
opened.outcome_seen("set_volume", O(True, "Volume at 30%", {}), now=120.0)
check("another action in between does not withdraw it", opened.replaceable(50.0))
opened.outcome_seen("rewrite_text", O(True, "Here it is", {"replaceable": False}), now=130.0)
check("a rewrite that cannot go back (cut, terminal): no Replace", not opened.replaceable(0))
opened.outcome_seen("rewrite_text", O(True, "x", {"replaceable": True}), now=140.0)
opened.outcome_seen("replace_selection", O(True, "Done", {"log": "12 characters pasted"}), now=141.0)
check("after replacing: no Replace", not opened.replaceable(0))
opened.outcome_seen("rewrite_text", O(False, "no model", {"replaceable": True}), now=150.0)
check("a failed rewrite: no Replace", not opened.replaceable(0))
opened.outcome_seen("odd", O(True, "x", None), now=160.0)
check("an Outcome without data is fine", not opened.replaceable(0))
opened._replaceable = 0.0

# --------------------------------------------------------- ZETA mode markup
try:
    import gi
    gi.require_version("Gtk", "4.0")
    from core import zeta_mode
except (ImportError, ValueError):
    print("SKIP ZETA mode markup (python3-gi with GTK 4 is not installed here)")
else:
    m = zeta_mode.answer_markup("Done. **two prices** are missing <b>x</b> & `ls`", "#3A8DFF")
    check("bold is shown in the accent color", '<span foreground="#3A8DFF">two prices</span>' in m, m)
    check("markup in the answer is escaped", "&lt;b&gt;x&lt;/b&gt; &amp;" in m, m)
    check("code stays code", "<tt>ls</tt>" in m)

print("%d checks, %d failed" % (checks, failed))
sys.exit(1 if failed else 0)
