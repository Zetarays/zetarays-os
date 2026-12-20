#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the logic of the search panel (usr/local/bin/zeta-search) with
a stand-in for GTK, so they run on a build machine: the rows the panel
builds and their order (the answer first, files, "Inside files" with the
sentence and the folder, "Ask ZETA" last), what a question in plain words
does (the note, files named as typed first, the typed words searched when
nothing is found), results of an old search thrown away, the progress
line of the first index (shown only while a build runs and the panel is
visible, one read a second), and ZETA's answer to a question (6.0,
search/inline.py): which text is a question, the helper's lines, the row
while the answer is written, the helper stopped by a new letter or by
hiding the panel, exact answers and understood filters first. The real index is used, in a temporary home;
the file name search (find, plocate) is replaced.
It cannot tell how the panel looks or how fast it appears: that is checked
on a real session.

    python3 tools/tests/test_search_panel.py
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import types

ROOT = os.path.realpath(tempfile.mkdtemp(prefix="zeta-panel-smoke-"))
HOME = os.path.join(ROOT, "home", "u")
os.makedirs(os.path.join(HOME, "Documents"))
os.environ["HOME"] = HOME
os.environ["XDG_CONFIG_HOME"] = os.path.join(HOME, ".config")
os.environ["PATH"] = "/nonexistent"           # no tesseract/pdftotext: deterministic
HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))


class Widget:
    def __init__(self, *a, **k):
        self.kw = dict(k)
        self.children = []
        self.parent = None
        self.visible = k.get("visible", True)
        self.label = k.get("label", "")
        self.markup = None
        self.text = ""
        self.classes = list(k.get("css_classes", []))
        if k.get("child") is not None:
            self.append(k["child"])

    def append(self, child):
        self.children.append(child)
        child.parent = self

    def remove(self, child):
        self.children.remove(child)
        child.parent = None

    def set_child(self, child):
        self.children = [child]
        child.parent = self

    def get_parent(self):
        return self.parent

    def get_first_child(self):
        return self.children[0] if self.children else None

    def get_next_sibling(self):
        sib = self.parent.children
        i = sib.index(self)
        return sib[i + 1] if i + 1 < len(sib) else None

    def set_visible(self, v):
        self.visible = bool(v)

    def get_visible(self):
        return self.visible

    def set_label(self, t):
        self.label = t

    def get_label(self):
        return self.label

    def set_markup(self, m):
        self.markup = m

    def set_text(self, t):
        self.text = t

    def get_text(self):
        return self.text

    def get_active(self):
        return False

    def __getattr__(self, name):
        if name.startswith("_") or name in ("action", "path"):
            raise AttributeError(name)
        return lambda *a, **k: None


class ListBox(Widget):
    selected = None

    def get_selected_row(self):
        return self.selected if self.selected in self.children else None

    def select_row(self, row):
        self.selected = row

    def get_row_at_index(self, i):
        return self.children[i] if i < len(self.children) else None


class Any:
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Any()

    def __call__(self, *a, **k):
        return Any()


class Namespace(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return Any()


Gtk = Namespace("Gtk")
for name in ("ApplicationWindow", "Box", "Label", "SearchEntry", "ScrolledWindow", "Overlay", "Image",
             "ListBoxRow", "ToggleButton", "Button", "Separator", "GestureClick", "EventControllerKey",
             "Application"):
    setattr(Gtk, name, type(name, (Widget,), {}))
Gtk.ListBox = ListBox
GLib = Namespace("GLib")
IDLE, TIMEOUTS = [], []
GLib.idle_add = lambda f, *a, **k: (IDLE.append((f, a)), len(IDLE))[1]
GLib.timeout_add = lambda ms, f, *a: (TIMEOUTS.append((ms, f) + a), 1000 + len(TIMEOUTS))[1]
GLib.timeout_add_seconds = lambda s, f, *a: (TIMEOUTS.append((s, f)), 2000 + len(TIMEOUTS))[1]
GLib.source_remove = lambda i: None
GLib.PRIORITY_LOW = 300
gi = types.ModuleType("gi")
gi.require_version = lambda *a: None
repo = types.ModuleType("gi.repository")
repo.Gtk, repo.GLib = Gtk, GLib
for name in ("Gdk", "Gio", "Pango", "Gtk4LayerShell"):
    setattr(repo, name, Namespace(name))
repo.Gio.Icon = type("Icon", (), {})
sys.modules.update({"gi": gi, "gi.repository": repo})
apps = types.ModuleType("system.applications")
apps.menu = lambda: []
apps.gtk_icons = lambda: None
apps.spawn = lambda *a, **k: SPAWNED.append(a[0])
apps.SOURCES = {}
system = types.ModuleType("system")
system.applications = apps
# the real list of protected folders (no GTK in it): the indexer reads it
_spec = importlib.util.spec_from_file_location(
    "system.protected", os.path.join(CHROOT, "usr", "lib", "zeta", "system", "protected.py"))
system.protected = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(system.protected)
ui = types.ModuleType("ui")
ui.app_menu, ui.popup = Namespace("app_menu"), Namespace("popup")
sys.modules.update({"system": system, "system.applications": apps,
                    "system.protected": system.protected, "ui": ui,
                    "ui.app_menu": ui.app_menu, "ui.popup": ui.popup})
SPAWNED = []

path = os.path.join(CHROOT, "usr", "local", "bin", "zeta-search")
loader = importlib.machinery.SourceFileLoader("zeta_search", path)
spec = importlib.util.spec_from_loader("zeta_search", loader)
S = importlib.util.module_from_spec(spec)
loader.exec_module(S)



class Inline:
    def __init__(self, target=None, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


S.threading.Thread = Inline
COPIED = []
S.copy_text = COPIED.append
S.SearchWindow._path_icon = lambda self, path, folder: "text-x-generic"
passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
        print("FAIL", name, detail)


def write(rel, text):
    p = os.path.join(HOME, rel)
    with open(p, "w") as f:
        f.write(text)
    return p


A = write("Documents/budget.txt", "the quote for the windows is 4200 euro")
B = write("Documents/pdf from yesterday.txt", "a file with an odd name")
C = write("Documents/notes.md", "nothing here")
S.indexer.reindex()
NAMES = {}                               # query text -> [(path, is_folder)]
S.file_results = lambda q, limit=8: list(NAMES.get((q.text, q.has_filters()), []))[:limit]

win = S.SearchWindow(Any())
win.close = lambda: CLOSED.append(1)
CLOSED = []


def run(text):
    IDLE.clear()
    win.search.set_text(text)
    win._run_query()
    for f, a in list(IDLE):
        f(*a)
    return [(r.children[0].children[2].label, r.children[0].children[1].children[0].label)
            for r in win.listbox.children]


def row(i):
    return win.listbox.children[i]


def lines(i):
    return [c.label for c in row(i).children[0].children[1].children]


# ---- content result: "Inside files", sentence, folder
rows = run("quote windows")
check("content row", rows[0] == ("Inside files", "budget.txt"), rows)
check("content row lines: sentence then folder", lines(0)[1].startswith("the quote") and lines(0)[2] == "~/Documents",
      lines(0))
check("sentence in bold", "<b>quote</b>" in row(0).children[0].children[1].children[1].markup)
check("ask row is last", rows[-1] == ("ZETA", "Ask ZETA") and lines(len(rows) - 1)[1] == "“quote windows”", rows)
row(len(rows) - 1).action()
check("ask row sends the text to ZETA", SPAWNED[-1] == ["zeta-core", "--ask", "quote windows"] and CLOSED, SPAWNED)
check("no note for plain text", not win.note.visible)

# ---- one word: no ask row
rows = run("budget")
check("one word: no ask row", all(r[0] != "ZETA" for r in rows) and rows[0][1] == "budget.txt", rows)

# ---- an answer is the first row, Enter copies
rows = run("12*45")
check("answer first", rows[0] == ("Answer", "12*45 = 540"), rows)
win._activate_selected()
check("enter copies the result", COPIED == ["540"], COPIED)
rows = run("5 miles in km")
check("conversion, then ask row", rows[0] == ("Answer", "5 mi = 8.04672 km") and rows[-1][0] == "ZETA", rows)
check("no results label with only answer and ask rows", not win.empty.visible, win.empty.label)

# ---- nothing found: the ask row alone, selected
rows = run("what is the capital of France")
check("only the ask row", rows == [("ZETA", "Ask ZETA")], rows)
check("no results label under it", win.empty.visible and "No results" in win.empty.label, win.empty.label)
check("ask row selected", win.listbox.get_selected_row() is row(0))

# ---- a question in plain words
NAMES[("", True)] = [(C, False)]
NAMES[("pdf from yesterday", False)] = [(B, False)]
rows = run("pdf from yesterday")
check("understood note", win.note.visible and win.note.label.startswith("Understood as: type:pdf after:"), win.note.label)
check("file named as typed first, then the understood results, ask row last",
      [r[1] for r in rows] == ["pdf from yesterday.txt", "notes.md", "Ask ZETA"], rows)
NAMES[("", True)] = []
rows = run("pdf from yesterday")
check("understood but nothing found: the typed words are searched", rows[0][1] == "pdf from yesterday.txt", rows)
rows = run("type:pdf from yesterday")
check("explicit tokens: no note, no ask row, no answer", not win.note.visible and all(r[0] not in ("ZETA", "Answer")
                                                                                   for r in rows), rows)

# ---- stale results are dropped
win.search.set_text("quote windows")
IDLE.clear()
win._run_query()
pending = list(IDLE)
rows = run("budget")
for f, a in pending:
    f(*a)
titles = [r.children[0].children[1].children[0].label for r in win.listbox.children]
check("stale results dropped", titles == ["budget.txt"], titles)

# ---- ZETA's answer inside the panel (search/inline.py)
from search import inline  # noqa: E402
QDATA = json.load(open(os.path.join(HERE, "data", "search-inline.json"), encoding="utf-8"))
for text, want in QDATA["questions"]:
    check("question: %r" % text, inline.is_question(text) is want)
check("pause: a question mark starts sooner", inline.pause_ms("why?") < inline.pause_ms("why is it"))
check("request: one line of JSON", json.loads(inline.request("  why   is it? ")) == {"question": "why is it?"})
check("event: chunk", inline.event(b'{"chunk": "Par"}\n') == {"chunk": "Par"})
check("event: done", inline.event('{"done": true, "kind": "web"}') == {"done": True, "kind": "web", "text": ""})
for bad in (b"not json", b"[1]", b'{"done": true, "kind": "rm -rf"}', b'{"chunk": 3}'):
    check("event: refused %r" % bad, inline.event(bad) is None)
a = inline.Answer("why?")
check("answer row: before the pause, as Ask ZETA", a.row() == ("Ask ZETA", "“why?”"))
a.start()
check("answer row: thinking", a.row()[0] == "ZETA is thinking…")
a.feed({"chunk": "Because "})
a.feed({"chunk": "of the sun."})
check("answer row: written as it arrives", a.row() == ("Because of the sun.",
                                                       "ZETA is answering… · Enter: continue in ZETA"), a.row())
a.feed({"done": True, "kind": "answer", "text": "Because of the sun!"})
check("answer row: the final text", a.row() == ("Because of the sun!", "Enter: continue in ZETA"))
a.ended()
check("answer row: ended after done changes nothing", a.kind == "answer")
b = inline.Answer("why?")
b.start()
b.ended()
check("answer row: the helper died", b.row()[0] == "ZETA couldn't answer here.")
for kind, title in (("handoff", "ZETA can do this in her window."), ("web", "This needs a look online.")):
    c = inline.Answer("why?")
    c.feed({"done": True, "kind": kind, "text": ""})
    check("answer row: " + kind, c.row()[0] == title, c.row())
c = inline.Answer("q")
c.feed({"chunk": "x" * (inline.SHOWN_CHARS + 50)})
check("answer row: bounded", len(c.text) == inline.SHOWN_CHARS)


class Stdin:
    def __init__(self):
        self.data, self.closed = b"", False

    def write(self, b):
        self.data += b

    def close(self):
        self.closed = True


PROCS = []
LINES = [b'{"chunk": "Paris"}\n', b'{"chunk": " is the capital."}\n',
         b'{"done": true, "kind": "answer", "text": "Paris is the capital of France."}\n']


class FakeProc:
    def __init__(self, argv, stdin=None, stdout=None, stderr=None, env=None):
        PROCS.append(self)
        self.argv, self.env = argv, env
        self.stdin, self.stdout = Stdin(), list(LINES)
        self.returncode, self.terminated = None, False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated, self.returncode = True, -15

    def wait(self):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


real_subprocess = S.subprocess
S.subprocess = types.SimpleNamespace(Popen=FakeProc, PIPE=-1, DEVNULL=-3)
os.environ["LD_PRELOAD"] = "/usr/lib/x86_64-linux-gnu/libgtk4-layer-shell.so.0"
QUESTION = "what is the capital of France?"
TIMEOUTS.clear()
rows = run(QUESTION)
check("question: ZETA's row first, no Ask row at the end", rows == [("ZETA", "Ask ZETA")], rows)
check("question: the helper waits for a pause", TIMEOUTS and TIMEOUTS[-1][0] == inline.PAUSE_MARK_MS and not PROCS,
      TIMEOUTS)
IDLE.clear()
TIMEOUTS[-1][1](*TIMEOUTS[-1][2:])
check("helper: started alone, the question on its input", PROCS and PROCS[-1].argv == [inline.HELPER]
      and json.loads(PROCS[-1].stdin.data) == {"question": QUESTION} and PROCS[-1].stdin.closed)
check("helper: without the layer shell library", "LD_PRELOAD" not in PROCS[-1].env)
for f, args in list(IDLE):
    f(*args)
check("answer: written in the first row", lines(0)[:2] == ["Paris is the capital of France.",
                                                          "Enter: continue in ZETA"], lines(0))
check("answer: the row is selected", win.listbox.get_selected_row() is row(0))
os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="zeta-search-run-")
win._activate_selected()
check("Enter: the finished answer goes to ZETA, no second generation",
      SPAWNED[-1][:2] == ["zeta-core", "--answered"] and CLOSED, SPAWNED[-1])
check("Enter: ZETA reads the question and the answer back",
      inline.take_carry(SPAWNED[-1][2]) == (QUESTION, "Paris is the capital of France."))

# a new letter stops the helper still writing; old lines are thrown away
S.threading.Thread = lambda target=None, args=(), daemon=None: types.SimpleNamespace(start=lambda: None)
run(QUESTION)
TIMEOUTS[-1][1](*TIMEOUTS[-1][2:])
running = PROCS[-1]
old_gen = win._gen
win._schedule()
check("typing on: the helper stops", running.terminated and win._answer_proc is None)
run("what is the capital of Italy?")
win._answer_event(old_gen, {"chunk": "Paris"})
check("typing on: old lines dropped", lines(0)[0] == "Ask ZETA", lines(0))
TIMEOUTS[-1][1](*TIMEOUTS[-1][2:])
running = PROCS[-1]
win.hide_panel()
check("hidden panel: the helper stops", running.terminated and not win.visible)
win.visible = True
S.threading.Thread = Inline

# the pause is forgotten when the text changes before it ends
TIMEOUTS.clear()
run(QUESTION)
pending = TIMEOUTS[-1]
n = len(PROCS)
run("budget")
pending[1](*pending[2:])
check("a stale pause starts nothing", len(PROCS) == n)
# exact answers and understood filters come first: no helper
rows = run("what day is tomorrow?")
check("exact answer: first, then the plain Ask ZETA row, no helper", rows[0][0] == "Answer"
      and rows[-1] == ("ZETA", "Ask ZETA") and win._answer_row is None and win._ask_row is not None, rows)
rows = run("pdf from yesterday?")
check("understood filters: no ZETA answer", win._answer_row is None and win.note.visible, rows)

# ---- «Do it for me»: a task on the computer goes to ZETA, who uses the computer there
for text, want in QDATA["tasks"] + [["book me a table for two tonight", True], ["use the computer to close the tabs",
                                                                              True], ["do it for me", False]]:
    check("task: %r" % text, inline.is_task(text) is want)
n = len(PROCS)
rows = run("book me a table for two tonight")
check("task: «Do it for me» in place of Ask ZETA, no helper",
      rows[-1] == ("ZETA", "Do it for me") and ("ZETA", "Ask ZETA") not in rows and len(PROCS) == n
      and lines(len(rows) - 1)[1] == "ZETA uses the computer: “book me a table for two tonight”", rows)
CLOSED.clear()
row(len(rows) - 1).action()
check("task: ZETA's window gets it in a private file, not on the command line",
      SPAWNED[-1][:2] == ["zeta-core", "--do"] and "table" not in " ".join(SPAWNED[-1]) and CLOSED, SPAWNED[-1])
check("task: ZETA reads the request back, once", inline.take_task(SPAWNED[-1][2]) == "book me a table for two tonight"
      and inline.take_task(SPAWNED[-1][2]) == "")
TIMEOUTS.clear()
rows = run(QDATA["task_question"])
check("a task asked as a question: ZETA's answer first, «Do it for me» last",
      win._answer_row is row(0) and rows[-1] == ("ZETA", "Do it for me") and len(rows) == 2, rows)
rows = run("fallo tu")
check("«do it for me» alone: nothing to do, the plain Ask ZETA row", rows[-1] == ("ZETA", "Ask ZETA"), rows)
S.subprocess = real_subprocess
os.environ.pop("LD_PRELOAD", None)

# ---- prepare clears everything
win.prepare()
check("prepare", win.listbox.children == [] and not win.note.visible and win._ask_row is None
      and win._answer_row is None)

# ---- progress line
win.visible = True
IDLE.clear()
TIMEOUTS.clear()
win.watch_index()
IDLE[-1][0]()
check("no build running: no line, no timer", not win.progress.visible and TIMEOUTS == [], TIMEOUTS)
with open(S.indexer.STATE, "w") as f:
    json.dump({"phase": "first", "running": True, "done": 1240, "total": 3900, "pid": os.getpid(),
               "updated": time.time()}, f)
IDLE.clear()
win.watch_index()
IDLE[-1][0]()
check("build running: line and one-second timer", win.progress.visible and TIMEOUTS and TIMEOUTS[-1][0] == 1
      and win.progress.label in ("Reading your files: 1240 of about 3900", "Reading your files: 1,240 of about 3,900"),
      (win.progress.label, TIMEOUTS))
win.visible = False
TIMEOUTS[-1][1]()
check("hidden panel: the timer stops", not win.progress.visible and len(TIMEOUTS) == 1, TIMEOUTS)
win.visible = True
with open(S.indexer.STATE, "w") as f:
    json.dump({"phase": "first", "running": False, "complete": True, "done": 3900, "total": 3900}, f)
n = len(TIMEOUTS)
win._index_progress()
check("build done: the line goes away", not win.progress.visible and len(TIMEOUTS) == n)

# ---- cost of what runs on a keystroke (pure part), after the warm up
t0 = time.perf_counter()
for _ in range(200):
    S.natural.interpret("pdf from yesterday")
    S.answers.answer("pdf from yesterday")
    S.Q.parse_query("pdf from yesterday")
per = (time.perf_counter() - t0) / 200 * 1000
check("what a keystroke adds is far below a millisecond or two (%.3f ms here)" % per, per < 5.0, per)

shutil.rmtree(ROOT, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
