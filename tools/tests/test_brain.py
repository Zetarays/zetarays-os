#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA's brain at the first start of a lite image (6.0): the pinned models
(intelligence/model_store.py), the resumable download and the state machine
(intelligence/brain.py), the welcome step (core/firstrun.py).

No internet: the registry is a local http.server in this process, with
ranges, redirects, dropped connections and damaged files on request. No
root: the helper's copy (install_blob) runs into a temporary store.

    python3 tools/tests/test_brain.py
"""
import hashlib
import http.server
import json
import os
import socket
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
CHROOT = os.path.join(HERE, "..", "..", "live-build", "config", "includes.chroot")
sys.path.insert(0, os.path.join(CHROOT, "usr", "lib", "zeta"))
os.environ.setdefault("ZETA_I18N_DATA", os.path.join(CHROOT, "usr", "share", "zeta", "i18n-data"))
TMP = tempfile.mkdtemp(prefix="zeta-brain-test-")
os.environ["HOME"] = TMP                       # nothing of the user's is read or written
os.environ["LANGUAGE"] = "en"

from core import firstrun  # noqa: E402
from intelligence import brain, model_store as S  # noqa: E402

passed = failed = 0


def check(name, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print("OK  ", name)
    else:
        failed += 1
        print("FAIL", name, detail)


def raises(kind, fn, *args, **kw):
    try:
        fn(*args, **kw)
    except S.StoreError as e:
        return e.kind == kind
    return False


# --- the pinned manifests shipped in the image ------------------------------------
REAL = S.pinned()
check("pins: the two chat models and the embedding model are pinned",
      {"qwen3:4b-instruct", "granite4.2:3b", "granite-embedding:278m"} <= set(REAL), REAL)
for model in REAL:
    pin = S.load_pin(model)
    check("pins: %s is valid (%s GB)" % (model, "%.2f" % (S.total_size(pin) / 1e9)), S.total_size(pin) > 1e5)
    check("pins: %s carries no path of the computer it came from" % model,
          "from" not in open(S.pin_path(model)).read())
with open(os.path.join(HERE, "..", "download-ai-model.sh"), encoding="utf-8") as f:
    shipped = [line.split('"')[1].split() for line in f if line.startswith("MODELS=")][0]
check("pins: every model of tools/download-ai-model.sh is pinned", set(shipped) <= set(REAL), shipped)
for bad in ("../x:y", "qwen3", "a:b/c", "Q:b", "a:..", ""):
    check("names: %r is refused" % bad, raises("pin", S.split, bad))

lite = S.exclusive(shipped)
check("lite: the chat manifests are left out",
      all(os.path.join(S.MANIFESTS, *m.split(":")) in lite for m in shipped))
emb = {d for d, _s in S.blobs(S.load_pin("granite-embedding:278m"))}
check("lite: no file of the embedding model is left out",
      not any(S.blob_name(d) in p for p in lite for d in emb))
check("lite: the large chat files are left out",
      all(os.path.join("blobs", S.blob_name(d)) in lite
          for m in shipped for d, size in S.blobs(S.load_pin(m)) if size > 1e8))


# --- a fake registry ----------------------------------------------------------------
def make_pins(root, models):
    """Pinned manifests of fake models; returns {digest: bytes}."""
    data = {}
    for model, parts in models.items():
        name, tag = model.split(":")
        entries = []
        for kind, body in parts:
            digest = "sha256:" + hashlib.sha256(body).hexdigest()
            data[digest] = body
            entries.append({"mediaType": "application/vnd.ollama.image." + kind,
                            "digest": digest, "size": len(body)})
        os.makedirs(os.path.join(root, name), exist_ok=True)
        with open(os.path.join(root, name, tag), "w") as f:
            json.dump({"schemaVersion": 2, "config": entries[0], "layers": entries[1:]}, f)
    return data


BIG = os.urandom(3 * S.CHUNK + 12345)
PINS = os.path.join(TMP, "pins")
BLOBS = make_pins(PINS, {
    "fakechat:1b": [("config", b'{"model_format":"gguf"}'), ("model", BIG), ("license", b"MIT")],
    "granite-embedding:tiny": [("config", b'{"e":1}'), ("model", os.urandom(200000))],
})
DIGEST_BIG = "sha256:" + hashlib.sha256(BIG).hexdigest()
MODE = {}            # what the server does next: ignore_range, drop_after, corrupt
SEEN = []            # the Range header of every request for a blob


class Registry(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def do_GET(self):
        if self.path.startswith("/v2/library/"):           # the registry sends to its storage
            self.send_response(307)
            self.send_header("Location", "/cdn/" + self.path.rsplit("/", 1)[-1])
            self.end_headers()
            return
        digest = self.path.rsplit("/", 1)[-1]
        body = BLOBS.get(digest)
        if body is None:
            self.send_error(404)
            return
        SEEN.append(self.headers.get("Range"))
        if MODE.pop("corrupt", False):
            body = bytes(len(body))
        start = 0
        rng = self.headers.get("Range", "")
        if rng.startswith("bytes=") and not MODE.get("ignore_range"):
            start = int(rng[6:].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, len(body) - 1, len(body)))
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(body) - start))
        self.end_headers()
        drop = MODE.pop("drop_after", None)
        sent = 0
        for i in range(start, len(body), 65536):
            piece = body[i:i + 65536]
            if drop is not None and sent + len(piece) > drop:
                self.wfile.write(piece[:drop - sent])
                self.wfile.flush()
                self.connection.shutdown(socket.SHUT_RDWR)
                return
            try:
                self.wfile.write(piece)
            except OSError:                                   # the client stopped (pause)
                return
            sent += len(piece)


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Registry)
threading.Thread(target=server.serve_forever, daemon=True).start()
REG = "http://127.0.0.1:%d/v2/library" % server.server_address[1]
UA = "zeta-test"
STATE = os.path.join(TMP, "state")
pause_flag = os.path.join(STATE, "pause")


def fresh(path):
    for p in (path, path + ".partial"):
        if os.path.exists(p):
            os.unlink(p)


# --- download_blob: resume, ranges, damage --------------------------------------------
part = os.path.join(TMP, "big.partial")
url = S.blob_url("fakechat:1b", DIGEST_BIG, REG)
SEEN.clear()
check("download: a whole file, through the registry's redirect",
      S.download_blob(url, part, DIGEST_BIG, len(BIG), UA) and open(part, "rb").read() == BIG)
check("download: the first request asks no range", SEEN == [None], SEEN)

with open(part, "wb") as f:
    f.write(BIG[:1000000])
SEEN.clear()
check("resume: goes on from the part already here", S.download_blob(url, part, DIGEST_BIG, len(BIG), UA)
      and open(part, "rb").read() == BIG)
check("resume: asked only the missing bytes", SEEN == ["bytes=1000000-"], SEEN)

with open(part, "wb") as f:
    f.write(BIG[:1000000])
MODE["ignore_range"] = True
check("resume: a server that ignores the range gives the whole file again",
      S.download_blob(url, part, DIGEST_BIG, len(BIG), UA) and open(part, "rb").read() == BIG)
MODE.clear()

fresh(part)
MODE["drop_after"] = 1500000
SEEN.clear()
check("network: a connection lost halfway is resumed", S.download_blob(url, part, DIGEST_BIG, len(BIG), UA)
      and open(part, "rb").read() == BIG)
check("network: the second request started where the first stopped",
      len(SEEN) == 2 and SEEN[1] is not None and int(SEEN[1][6:-1]) > 0, SEEN)

fresh(part)
MODE["corrupt"] = True
check("digest: a damaged file is refused", raises("digest", S.download_blob, url, part, DIGEST_BIG, len(BIG), UA))
check("digest: and deleted", not os.path.exists(part))

with open(part, "wb") as f:
    f.write(BIG + b"extra")
check("size: a part longer than the pinned size starts over",
      S.download_blob(url, part, DIGEST_BIG, len(BIG), UA) and os.path.getsize(part) == len(BIG))

fresh(part)
check("stop: asked to stop, it stops and keeps the part",
      S.download_blob(url, part, DIGEST_BIG, len(BIG), UA, should_stop=lambda: True) is False)
missing = "sha256:" + "0" * 64
check("http: a file the registry doesn't have",
      raises("http", S.download_blob, S.blob_url("fakechat:1b", missing, REG), part, missing, 10, UA))
closed = socket.socket()
closed.bind(("127.0.0.1", 0))
OFF = "http://127.0.0.1:%d/v2/library" % closed.getsockname()[1]
closed.close()
check("offline: no registry", raises("offline", S.download_blob, S.blob_url("fakechat:1b", DIGEST_BIG, OFF),
                                     part, DIGEST_BIG, len(BIG), UA))


# --- install_blob: the root helper's copy ---------------------------------------------
STORE = os.path.join(TMP, "store")
os.makedirs(os.path.join(STORE, "blobs"))
src = os.path.join(TMP, "staged")
with open(src, "wb") as f:
    f.write(BIG)
S.install_blob(src, STORE, DIGEST_BIG, len(BIG))
dest = S.blob_path(STORE, DIGEST_BIG)
check("install: the copy is the pinned file, readable by all",
      open(dest, "rb").read() == BIG and os.stat(dest).st_mode & 0o777 == 0o644)
os.unlink(dest)
with open(src, "wb") as f:
    f.write(bytes(len(BIG)))
check("install: same size, other bytes: refused", raises("digest", S.install_blob, src, STORE, DIGEST_BIG, len(BIG)))
check("install: nothing left in the store", os.listdir(os.path.join(STORE, "blobs")) == [],
      os.listdir(os.path.join(STORE, "blobs")))
check("install: a file of another size is refused", raises("staged", S.install_blob, src, STORE, DIGEST_BIG, 5))
link = os.path.join(TMP, "link")
os.symlink("/etc/hosts", link)
check("install: a link is refused", raises("staged", S.install_blob, link, STORE, DIGEST_BIG, len(BIG)))
os.mkfifo(os.path.join(TMP, "fifo"))
check("install: a pipe is refused", raises("staged", S.install_blob, os.path.join(TMP, "fifo"), STORE,
                                           DIGEST_BIG, len(BIG)))


# --- brain: what is offered, the worker and its states ---------------------------------
def helper(names):
    """What zeta-brain-install does, into the test store."""
    for model in names:
        for d, size in S.blobs(S.load_pin(model, PINS)):
            if not S.has_blob(S.blob_path(STORE, d), size):
                S.install_blob(S.blob_path(STATE, d), STORE, d, size)
    for model in names:
        S.write_manifest(model, STORE, PINS)
    return "", ""


def run(**kw):
    return brain.run(STORE, PINS, STATE, REG, kw.pop("install", helper), UA)


check("needed: no store at all is not a ZETA RAYS system", not brain.needed(os.path.join(TMP, "none")))
check("needed: an empty store has no brain", brain.needed(STORE))
offer = brain.offer(STORE, PINS, STATE)
check("offer: the chat model first, then the missing embedding model",
      offer.get("models") == ["fakechat:1b", "granite-embedding:tiny"], offer)
total = sum(len(b) for b in BLOBS.values())
check("offer: the size of everything to download", offer.get("total") == total == offer.get("left"), offer)
check("state: idle before anything was asked", brain.read_state(STATE) == {"state": "idle"})

closed_reg = REG
REG = OFF
check("offline: the worker fails, and says why", run() == 1 and brain.read_state(STATE).get("reason") == "offline",
      brain.read_state(STATE))
check("offline: a clear sentence", "internet" in brain.status_text(brain.read_state(STATE)))
REG = closed_reg

margin = brain.MARGIN
brain.MARGIN = 10 ** 18
check("disk: not enough room, nothing downloaded", run() == 1 and brain.read_state(STATE).get("reason") == "disk")
brain.MARGIN = margin

class PauseAfterFirstMegabyte(brain._Progress):
    """The user clicks Pause while the big file comes."""

    def __call__(self, in_file):
        super().__call__(in_file)
        if in_file >= S.CHUNK:
            brain.pause(STATE)


progress = brain._Progress
brain._Progress = PauseAfterFirstMegabyte
check("pause: the worker stops when asked", run() == 0 and brain.read_state(STATE)["state"] == "paused",
      brain.read_state(STATE))
brain._Progress = progress
kept = brain.downloaded(brain.missing_blobs(offer["models"], STORE, PINS), STATE)
check("pause: what came stays", 0 < kept < total, kept)
check("pause: Settings shows how far it is", brain.offer(STORE, PINS, STATE)["left"] == total - kept)

os.unlink(pause_flag)
SEEN.clear()
check("resume: the worker finishes and installs", run() == 0 and brain.read_state(STATE)["state"] == "done",
      brain.read_state(STATE))
check("resume: the big file went on with a range", any(r and r != "bytes=0-" for r in SEEN), SEEN)
check("done: every model is installed", all(S.installed(m, STORE, PINS) for m in offer["models"]))
check("done: the downloaded copies are gone", not [n for n in os.listdir(os.path.join(STATE, "blobs"))
                                                   if n.startswith("sha256-")])
check("done: ZETA has a brain", not brain.needed(STORE) and brain.offer(STORE, PINS, STATE) == {})
check("done: nothing more to do", run() == 0 and brain.read_state(STATE)["state"] == "done")

# the helper is refused (password dialog closed): the files stay for next time
import shutil  # noqa: E402
shutil.rmtree(STORE)
os.makedirs(os.path.join(STORE, "blobs"))
check("install refused: failed, canceled", run(install=lambda names: ("canceled", "")) == 1
      and brain.read_state(STATE).get("reason") == "canceled")
check("install refused: the downloaded files are kept",
      brain.offer(STORE, PINS, STATE)["left"] == 0)
big = os.path.join(STATE, "blobs", S.blob_name(DIGEST_BIG))
with open(big, "r+b") as f:
    f.write(b"X")                                  # changed after it was checked
check("helper digest: failed, damaged", run(install=lambda names: ("digest", "")) == 1
      and brain.read_state(STATE).get("reason") == "digest")
check("helper digest: only the changed file is deleted",
      not os.path.exists(big) and brain.offer(STORE, PINS, STATE)["left"] == len(BIG))
SEEN.clear()
check("helper digest: Resume downloads it again and installs", run() == 0 and len(SEEN) == 1
      and brain.read_state(STATE)["state"] == "done", SEEN)
shutil.rmtree(STORE)
os.makedirs(os.path.join(STORE, "blobs"))
run(install=lambda names: ("canceled", ""))
SEEN.clear()
check("install refused: Resume installs without downloading again", run() == 0 and SEEN == [], SEEN)

# a worker that died (logout, power cut) is paused, not "downloading" forever
brain.write_state(STATE, "downloading", done=1, total=2)
check("stale: a download without its process reads as paused", brain.read_state(STATE)["state"] == "paused")
import fcntl  # noqa: E402
fd = os.open(os.path.join(STATE, "lock"), os.O_RDWR)
fcntl.flock(fd, fcntl.LOCK_EX)
check("lock: a running worker is seen", brain.worker_running(STATE)
      and brain.read_state(STATE)["state"] == "downloading")
check("lock: a second worker returns at once", run() == 0)
os.close(fd)
brain.pause(STATE)
check("pause: the flag is written", os.path.exists(pause_flag))
for reason in ("offline", "disk", "digest", "live", "canceled", "http", "install", "pin"):
    check("text: failure %s has a sentence" % reason, bool(brain.failure_text(reason, 10 ** 9)))

# the welcome
check("welcome: no brain step on a computer that has it", "brain" not in firstrun.plan(False, True))
steps = firstrun.plan(False, True, brain=True)
check("welcome: the brain step comes after Wi-Fi", steps.index("brain") == steps.index("wifi") + 1, steps)
w = firstrun.Welcome(["intro", "brain", "keys"], "en", False, "", "2.5")
w.next()
check("welcome: the step says the size", "2.5 GB" in w.text() and "2.5" in w.buttons()[0][1], w.text())
check("welcome: yes starts the download", w.click("yes")[0] == ("brain",) and w.step == "keys")
w = firstrun.Welcome(["intro", "brain", "keys"], "en", False, "", "2.5")
w.next()
check("welcome: later passes the step", ("brain",) not in w.click("no") and w.step == "keys")

server.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("%d passed, %d failed" % (passed, failed))
sys.exit(1 if failed else 0)
